"""RPG Save & Load Snapshot Engine."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

from core.config import get_effective_bool_setting
from engines import assistant_db
from engines.rpg.characters import get_all_characters_in_channel, get_or_create_rpg_character
from engines.rpg.journal import get_journey_notes
from engines.rpg.schema import _resolve, init_rpg_tables


# -------------------------------------------------------------
# 5. 冒險進度存檔與讀檔管理 (Save & Load Snapshot Engine)
# -------------------------------------------------------------
def save_game(channel_id: int, user_id: int, user_name: str, save_name: str) -> dict:
    """
    保存玩家在當前頻道的冒險進度（角色狀態機 + 隊伍全員快照 + 當前旅程所有獨立手記筆記快照）
    """
    _resolve("init_rpg_tables", init_rpg_tables)()
    char = _resolve("get_or_create_rpg_character", get_or_create_rpg_character)(channel_id, user_id, user_name)
    party = _resolve("get_all_characters_in_channel", get_all_characters_in_channel)(channel_id)
    party_json = json.dumps(party, ensure_ascii=False)
    notes = _resolve("get_journey_notes", get_journey_notes)(channel_id)
    notes_json = json.dumps(notes, ensure_ascii=False)
    now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")

    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """INSERT INTO rpg_saves
               (user_id, user_name, save_name, char_name, char_class, hp, max_hp, inventory, location, current_quest, journey_notes_json, party_json, profile_json, saved_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(user_id, save_name) DO UPDATE SET
               user_name=excluded.user_name,
               char_name=excluded.char_name,
               char_class=excluded.char_class,
               hp=excluded.hp,
               max_hp=excluded.max_hp,
               inventory=excluded.inventory,
               location=excluded.location,
               current_quest=excluded.current_quest,
               journey_notes_json=excluded.journey_notes_json,
               party_json=excluded.party_json,
               profile_json=excluded.profile_json,
               saved_at=excluded.saved_at
            """,
            (
                user_id,
                user_name,
                save_name.strip(),
                char["char_name"],
                char["char_class"],
                char["hp"],
                char["max_hp"],
                json.dumps(char["inventory"], ensure_ascii=False),
                char["location"],
                char["current_quest"],
                notes_json,
                party_json,
                json.dumps(char.get("profile", {}), ensure_ascii=False),
                now_str
            )
        )
        conn.commit()

    return {
        "save_name": save_name.strip(),
        "char_name": char["char_name"],
        "char_class": char["char_class"],
        "hp": char["hp"],
        "max_hp": char["max_hp"],
        "inventory": char["inventory"],
        "party_count": len(party),
        "location": char["location"],
        "current_quest": char["current_quest"],
        "notes_count": len(notes),
        "saved_at": now_str
    }


def load_game(channel_id: int, user_id: int, user_name: str, save_name: str) -> Optional[dict]:
    """
    載入存檔進度至當前頻道/討論串（還原小隊全員角色狀態機與所有獨立手記筆記）
    """
    _resolve("init_rpg_tables", init_rpg_tables)()
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        # 優先搜尋該使用者的存檔
        cursor.execute(
            "SELECT * FROM rpg_saves WHERE user_id = ? AND save_name = ?",
            (user_id, save_name.strip())
        )
        row = cursor.fetchone()
        if not row:
            # 支援同伺服器/伴侶共享存檔（搜尋同名存檔）
            cursor.execute(
                "SELECT * FROM rpg_saves WHERE save_name = ? ORDER BY saved_at DESC LIMIT 1",
                (save_name.strip(),)
            )
            row = cursor.fetchone()

        if not row:
            return None

        save_data = dict(row)
        now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")

        # 1. 還原/覆寫 rpg_characters (若有 party_json 則同步還原隊伍全員，否則還原單人)
        saved_party = []
        try:
            saved_party = json.loads(save_data.get("party_json", "[]"))
        except Exception:
            saved_party = []

        if saved_party:
            for p in saved_party:
                pinv = json.dumps(p["inventory"], ensure_ascii=False) if isinstance(p["inventory"], list) else p["inventory"]
                prof_json = json.dumps(p.get("profile", {}), ensure_ascii=False) if isinstance(p.get("profile"), dict) else p.get("profile_json", "{}")
                cursor.execute(
                    """INSERT INTO rpg_characters 
                       (channel_id, user_id, user_name, char_name, char_class, hp, max_hp, inventory, location, current_quest, profile_json, is_in_party, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                       ON CONFLICT(channel_id, user_id) DO UPDATE SET
                       char_name=excluded.char_name,
                       char_class=excluded.char_class,
                       hp=excluded.hp,
                       max_hp=excluded.max_hp,
                       inventory=excluded.inventory,
                       location=excluded.location,
                       current_quest=excluded.current_quest,
                       profile_json=excluded.profile_json,
                       is_in_party=1,
                       updated_at=excluded.updated_at
                    """,
                    (
                        channel_id,
                        p["user_id"],
                        p["user_name"],
                        p["char_name"],
                        p["char_class"],
                        p["hp"],
                        p["max_hp"],
                        pinv,
                        p["location"],
                        p["current_quest"],
                        prof_json,
                        now_str
                    )
                )
        else:
            prof_json = save_data.get("profile_json", "{}")
            cursor.execute(
                """INSERT INTO rpg_characters 
                   (channel_id, user_id, user_name, char_name, char_class, hp, max_hp, inventory, location, current_quest, profile_json, is_in_party, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                   ON CONFLICT(channel_id, user_id) DO UPDATE SET
                   char_name=excluded.char_name,
                   char_class=excluded.char_class,
                   hp=excluded.hp,
                   max_hp=excluded.max_hp,
                   inventory=excluded.inventory,
                   location=excluded.location,
                   current_quest=excluded.current_quest,
                   profile_json=excluded.profile_json,
                   is_in_party=1,
                   updated_at=excluded.updated_at
                """,
                (
                    channel_id,
                    user_id,
                    user_name,
                    save_data["char_name"],
                    save_data["char_class"],
                    save_data["hp"],
                    save_data["max_hp"],
                    save_data["inventory"],
                    save_data["location"],
                    save_data["current_quest"],
                    prof_json,
                    now_str
                )
            )

        # 2. 清除該頻道當前筆記並還原存檔中的筆記
        cursor.execute("DELETE FROM rpg_journey_notes WHERE channel_id = ?", (channel_id,))
        try:
            saved_notes = json.loads(save_data.get("journey_notes_json", "[]"))
        except Exception:
            saved_notes = []

        for n in saved_notes:
            cursor.execute(
                """INSERT INTO rpg_journey_notes (channel_id, user_id, user_name, note_type, content, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    channel_id,
                    n.get("user_id", user_id),
                    n.get("user_name", user_name),
                    n.get("note_type", "clue"),
                    n.get("content", ""),
                    n.get("created_at", now_str)
                )
            )

        conn.commit()

        try:
            inv = json.loads(save_data["inventory"])
        except Exception:
            inv = []

        party_count = len(saved_party) if saved_party else 1

        return {
            "save_name": save_data["save_name"],
            "saved_by": save_data.get("user_name", ""),
            "char_name": save_data["char_name"],
            "char_class": save_data["char_class"],
            "hp": save_data["hp"],
            "max_hp": save_data["max_hp"],
            "inventory": inv,
            "party_count": party_count,
            "location": save_data["location"],
            "current_quest": save_data["current_quest"],
            "notes_count": len(saved_notes),
            "saved_at": save_data["saved_at"]
        }


def list_saves(user_id: Optional[int] = None, only_own: bool = False) -> list[dict]:
    """列出冒險存檔清單"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        if only_own and user_id:
            cursor.execute("SELECT * FROM rpg_saves WHERE user_id = ? ORDER BY saved_at DESC", (user_id,))
        else:
            cursor.execute("SELECT * FROM rpg_saves ORDER BY saved_at DESC")
        rows = cursor.fetchall()
        saves = []
        for r in rows:
            d = dict(r)
            try:
                d["inventory"] = json.loads(d["inventory"])
            except Exception:
                d["inventory"] = []
            try:
                d["journey_notes"] = json.loads(d.get("journey_notes_json", "[]"))
            except Exception:
                d["journey_notes"] = []
            saves.append(d)
        return saves


def delete_save(
    save_name: str,
    user_id: Optional[int] = None,
    *,
    enable_japanese_mode: Optional[bool] = None,
) -> bool:
    """刪除指定存檔（社群模式下僅允許存檔建立者本人刪除，情侶模式下可共同管理）"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    is_jp_mode = (
        bool(enable_japanese_mode)
        if enable_japanese_mode is not None
        else get_effective_bool_setting("enable_japanese_mode", "ENABLE_JAPANESE_MODE", default=True)
    )
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        if user_id:
            cursor.execute("DELETE FROM rpg_saves WHERE user_id = ? AND save_name = ?", (user_id, save_name.strip()))
            if cursor.rowcount > 0:
                conn.commit()
                return True
            if not is_jp_mode:
                # 社群模式下禁止刪除他人建立的存檔
                return False
        elif not is_jp_mode:
            return False
        cursor.execute("DELETE FROM rpg_saves WHERE save_name = ?", (save_name.strip(),))
        conn.commit()
        return cursor.rowcount > 0
