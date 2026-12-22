"""RPG Save & Load Snapshot Engine."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

from core.config import get_effective_bool_setting
from engines import assistant_db
from engines.rpg.schema import _resolve, init_rpg_tables


def _visible_saves(conn, user_id, guild_id, *, only_own=False, name=None):
    """Share a single authorization rule between autocomplete, list, load and delete."""
    if not user_id:
        return []
    return conn.execute(
        """SELECT s.* FROM rpg_saves s
           WHERE ((s.guild_id IN (0, :guild) AND s.user_id = :uid)
              OR (:shared AND s.guild_id = :guild AND s.guild_id > 0 AND EXISTS (
                  SELECT 1 FROM rpg_save_members m WHERE m.save_id = s.id AND m.user_id = :uid
              )))
             AND (:name IS NULL OR s.save_name = :name)
           ORDER BY (s.user_id = :uid) DESC, (s.guild_id = :guild) DESC, saved_at DESC, id DESC""",
        {"uid": user_id, "guild": guild_id, "shared": not only_own, "name": name},
    ).fetchall()


def _character(data):
    char = dict(data)
    inventory = char["inventory"]
    if isinstance(inventory, str):
        inventory = json.loads(inventory)
    profile = char["profile"] if "profile" in char else json.loads(char.get("profile_json", "{}"))
    if (not isinstance(inventory, list) or not all(isinstance(i, str) for i in inventory)
            or not isinstance(profile, dict)
            or not all(isinstance(char[k], str) for k in (
                "user_name", "char_name", "char_class", "location", "current_quest"))
            or not all(type(char[k]) is int for k in ("user_id", "hp", "max_hp"))
            or char["user_id"] <= 0 or not 0 <= char["hp"] <= char["max_hp"]):
        raise ValueError("角色資料格式錯誤")
    char.update(inventory=inventory, profile=profile)
    return char


def save_game(channel_id: int, user_id: int, user_name: str, save_name: str, *, guild_id: int = 0) -> dict:
    """在同一筆交易內保存已入隊成員、分享名單與手記。"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with assistant_db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        party = [_character(row) for row in conn.execute(
            "SELECT * FROM rpg_characters WHERE channel_id = ? AND COALESCE(is_in_party,1)=1 ORDER BY id",
            (channel_id,),
        )]
        char = next((member for member in party if member["user_id"] == user_id), None)
        if char is None:
            raise PermissionError("請先加入當前隊伍")
        notes = [dict(row) for row in conn.execute(
            "SELECT * FROM rpg_journey_notes WHERE channel_id = ? ORDER BY id", (channel_id,)
        )]
        party_json = json.dumps(party, ensure_ascii=False)
        notes_json = json.dumps(notes, ensure_ascii=False)
        cursor = conn.cursor()
        cursor.execute(
            """INSERT INTO rpg_saves
               (guild_id, user_id, user_name, save_name, char_name, char_class, hp, max_hp, inventory, location, current_quest, journey_notes_json, party_json, profile_json, saved_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, user_id, save_name) DO UPDATE SET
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
                guild_id,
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
        save_id = conn.execute(
            "SELECT id FROM rpg_saves WHERE guild_id = ? AND user_id = ? AND save_name = ?",
            (guild_id, user_id, save_name.strip()),
        ).fetchone()[0]
        conn.execute("DELETE FROM rpg_save_members WHERE save_id = ?", (save_id,))
        conn.executemany("INSERT INTO rpg_save_members VALUES (?, ?)",
                         [(save_id, member["user_id"]) for member in party])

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


def _decode_snapshot(row):
    try:
        owner = _character(row)
        party = json.loads(row["party_json"])
        notes = json.loads(row["journey_notes_json"])
        if not isinstance(party, list) or not isinstance(notes, list):
            raise ValueError
        if not party and row["guild_id"]:
            raise ValueError
        members = [_character(p) for p in party] or [owner]  # legacy single-player save
        if len({m["user_id"] for m in members}) != len(members):
            raise ValueError
        for note in notes:
            if (not isinstance(note, dict) or type(note["user_id"]) is not int
                    or not all(isinstance(note[k], str) for k in ("user_name", "note_type", "content", "created_at"))):
                raise ValueError
        return owner, members, notes
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ValueError("存檔資料損毀") from exc


def load_game(
    channel_id: int, user_id: int, user_name: str, save_name: str, *,
    guild_id: int = 0, allow_overwrite_others: bool = False,
) -> Optional[dict]:
    """驗證整份存檔後，一次還原隊伍、手記與冒險狀態。"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with assistant_db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = _visible_saves(conn, user_id, guild_id, name=save_name.strip())
        if not rows:
            return None
        row = rows[0]
        owner, members, notes = _decode_snapshot(row)
        if row["guild_id"]:
            expected = {m[0] for m in conn.execute(
                "SELECT user_id FROM rpg_save_members WHERE save_id = ?", (row["id"],)
            )}
            if {m["user_id"] for m in members} != expected or owner["user_id"] not in expected:
                raise ValueError("存檔成員不符")
        if not allow_overwrite_others and conn.execute(
            "SELECT 1 FROM rpg_characters WHERE channel_id=? AND user_id<>? AND COALESCE(is_in_party,1)=1",
            (channel_id, user_id),
        ).fetchone():
            raise PermissionError("無法覆寫其他成員")
        conn.execute(
            "UPDATE rpg_characters SET is_in_party=0, updated_at=? WHERE channel_id=? AND COALESCE(is_in_party,1)=1",
            (now_str, channel_id),
        )
        for member in members:
            conn.execute(
                """INSERT INTO rpg_characters
                   (channel_id, user_id, user_name, char_name, char_class, hp, max_hp, inventory,
                    location, current_quest, profile_json, is_in_party, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                   ON CONFLICT(channel_id, user_id) DO UPDATE SET
                     user_name=excluded.user_name, char_name=excluded.char_name, char_class=excluded.char_class,
                     hp=excluded.hp, max_hp=excluded.max_hp, inventory=excluded.inventory,
                     location=excluded.location, current_quest=excluded.current_quest,
                     profile_json=excluded.profile_json, is_in_party=1, updated_at=excluded.updated_at""",
                (channel_id, member["user_id"], member["user_name"], member["char_name"], member["char_class"],
                 member["hp"], member["max_hp"], json.dumps(member["inventory"], ensure_ascii=False),
                 member["location"], member["current_quest"], json.dumps(member["profile"], ensure_ascii=False),
                 now_str),
            )
        conn.execute("DELETE FROM rpg_journey_notes WHERE channel_id = ?", (channel_id,))
        conn.executemany(
            """INSERT INTO rpg_journey_notes (channel_id, user_id, user_name, note_type, content, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [(channel_id, n["user_id"], n["user_name"], n["note_type"], n["content"], n["created_at"])
             for n in notes],
        )
        conn.execute(
            """INSERT INTO rpg_active_sessions (channel_id, is_active, started_at, updated_at)
               VALUES (?, 1, ?, ?) ON CONFLICT(channel_id) DO UPDATE SET is_active=1, updated_at=excluded.updated_at""",
            (channel_id, now_str, now_str),
        )
        result = {k: owner[k] for k in (
            "save_name", "char_name", "char_class", "hp", "max_hp", "inventory", "location", "current_quest", "saved_at"
        )}
        return dict(result, saved_by=owner["user_name"], party_count=len(members), notes_count=len(notes))


def list_saves(user_id: Optional[int] = None, only_own: bool = False, *, guild_id: int = 0) -> list[dict]:
    """列出冒險存檔清單"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    with assistant_db.get_conn() as conn:
        rows = _visible_saves(conn, user_id, guild_id, only_own=only_own)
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
    guild_id: int = 0,
) -> bool:
    """刪除指定存檔（社群模式下僅允許存檔建立者本人刪除，情侶模式下可共同管理）"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    is_jp_mode = (
        bool(enable_japanese_mode)
        if enable_japanese_mode is not None
        else get_effective_bool_setting("enable_japanese_mode", "ENABLE_JAPANESE_MODE", default=True)
    )
    with assistant_db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = _visible_saves(conn, user_id, guild_id, only_own=not is_jp_mode, name=save_name.strip())
        if not rows:
            return False
        return conn.execute("DELETE FROM rpg_saves WHERE id = ?", (rows[0]["id"],)).rowcount == 1
