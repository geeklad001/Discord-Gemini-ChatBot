"""RPG database schema initialization, session tracking, and shared facade helpers."""

from __future__ import annotations

import contextvars
import sqlite3
import sys
import threading
from datetime import datetime
from typing import Optional

from engines import assistant_db
from engines.assistant_db import TZ_TAIPEI as TZ_TAIPEI
from engines.assistant_db import current_discord_msg as current_discord_msg
from engines.assistant_db import get_conn as get_conn
from engines.assistant_db import get_db_path as get_db_path

_initialized_rpg_dbs: set[str] = set()
_init_rpg_lock = threading.Lock()
pending_rpg_check_requests: contextvars.ContextVar[Optional[list]] = contextvars.ContextVar(
    "pending_rpg_check_requests", default=None
)


def _get_facade():
    """取得向後相容門面模組 `engines.rpg_engine`（供測試 monkeypatch 動態解析）。"""
    return sys.modules.get("engines.rpg_engine")


def _resolve(name: str, default):
    """優先使用門面模組 `engines.rpg_engine` 上可能被測試替換的符號，否則回退至預設實作。"""
    facade = _get_facade()
    if facade is not None and hasattr(facade, name):
        return getattr(facade, name)
    return default


def _sanitize_untrusted_rpg_text(text: str, max_len: int) -> str:
    clean = str(text or "").replace("<untrusted_rpg_data>", "").replace("</untrusted_rpg_data>", "").strip()
    return clean[:max_len]


def init_rpg_tables():
    """初始化 RPG 狀態機、Lorebook 世界設定集、旅程手記與存檔資料表（每個資料庫實例僅執行一次）"""
    db_key = str(assistant_db.get_db_path())
    with _init_rpg_lock:
        if db_key in _initialized_rpg_dbs:
            return
        with assistant_db.get_conn() as conn:
            cursor = conn.cursor()
            # 1. 冒險角色與狀態機 (權威狀態 Authoritative State)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS rpg_characters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    user_name TEXT NOT NULL,
                    char_name TEXT DEFAULT '冒險者',
                    char_class TEXT DEFAULT '見習冒險者',
                    hp INTEGER DEFAULT 100,
                    max_hp INTEGER DEFAULT 100,
                    inventory TEXT DEFAULT '["隨身小刀", "火把x1", "乾糧x2"]',
                    location TEXT DEFAULT '冒險者酒館',
                    current_quest TEXT DEFAULT '展開新冒險',
                    profile_json TEXT DEFAULT '{}',
                    is_in_party INTEGER DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    UNIQUE(channel_id, user_id)
                )
            """)
            # 舊版資料庫平滑遷移：補上 is_in_party 欄位（既有角色維持在隊伍中）
            cursor.execute("PRAGMA table_info(rpg_characters)")
            existing_cols = {r[1] for r in cursor.fetchall()}
            if "is_in_party" not in existing_cols:
                cursor.execute("ALTER TABLE rpg_characters ADD COLUMN is_in_party INTEGER DEFAULT 1")
            # 2. 動態世界觀設定集 (Lorebook / World Info)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS lorebook (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    keywords TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            # 3. 當前旅程獨立手記與關鍵線索 (Journey Journal / Extra Memory)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS rpg_journey_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    user_name TEXT NOT NULL,
                    note_type TEXT DEFAULT 'clue',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            # 4. 冒險進度存檔快照 (Saves / Snapshots)
            # SQLite 需重建資料表才能更改 UNIQUE。舊存檔沒有伺服器資訊，
            # 保留原 ID，歸至 guild_id=0，僅原建立者可用。
            cursor.execute("BEGIN IMMEDIATE")
            old_cols = {r[1] for r in cursor.execute("PRAGMA table_info(rpg_saves)")}
            migrate = bool(old_cols) and "guild_id" not in old_cols
            if migrate:
                cursor.execute("ALTER TABLE rpg_saves RENAME TO rpg_saves_legacy")
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS rpg_saves (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL DEFAULT 0,
                    user_id INTEGER NOT NULL,
                    user_name TEXT DEFAULT '',
                    save_name TEXT NOT NULL,
                    char_name TEXT NOT NULL,
                    char_class TEXT NOT NULL,
                    hp INTEGER NOT NULL,
                    max_hp INTEGER NOT NULL,
                    inventory TEXT NOT NULL,
                    location TEXT NOT NULL,
                    current_quest TEXT NOT NULL,
                    journey_notes_json TEXT DEFAULT '[]',
                    party_json TEXT DEFAULT '[]',
                    profile_json TEXT DEFAULT '{}',
                    saved_at TEXT NOT NULL,
                    UNIQUE(guild_id, user_id, save_name)
                )
            """)
            if migrate:
                columns = [r[1] for r in cursor.execute("PRAGMA table_info(rpg_saves)") if r[1] in old_cols]
                if set(columns) != old_cols:
                    raise sqlite3.DatabaseError("舊 RPG 存檔含有未知欄位，已取消遷移以保留原資料")
                names = ", ".join(columns)
                cursor.execute(f"INSERT INTO rpg_saves ({names}) SELECT {names} FROM rpg_saves_legacy")
                cursor.execute("DROP TABLE rpg_saves_legacy")
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS rpg_save_members (
                    save_id INTEGER NOT NULL REFERENCES rpg_saves(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL,
                    PRIMARY KEY (save_id, user_id)
                )
            """)
            try:
                cursor.execute("ALTER TABLE rpg_characters ADD COLUMN profile_json TEXT DEFAULT '{}'")
            except sqlite3.OperationalError:
                pass
            # 5. 活躍冒險會話標記表 (Active RPG Sessions)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS rpg_active_sessions (
                    channel_id INTEGER PRIMARY KEY,
                    is_active INTEGER DEFAULT 1,
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            conn.commit()
        _initialized_rpg_dbs.add(db_key)


def set_rpg_session_active(channel_id: int, is_active: bool = True):
    """標記指定頻道或討論串當前是否正處於活躍的 TRPG 冒險中"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO rpg_active_sessions (channel_id, is_active, started_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                is_active = excluded.is_active,
                updated_at = excluded.updated_at
        """, (channel_id, 1 if is_active else 0, now_str, now_str))
        conn.commit()


def is_rpg_session_active(channel_id: int) -> bool:
    """查詢指定頻道或討論串是否為活躍的冒險會話"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT is_active FROM rpg_active_sessions WHERE channel_id = ?", (channel_id,))
        row = cursor.fetchone()
        if row:
            return bool(row[0])
    return False
