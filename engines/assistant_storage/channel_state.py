from datetime import datetime
from typing import Optional


def set_channel_reset(channel_id: int, reset_dt: datetime) -> None:
    """持久化紀錄頻道或討論串最後一次 !reset 的時間點（UTC ISO 8601）"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO channel_states (channel_id, reset_at)
            VALUES (?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET reset_at = excluded.reset_at
            """,
            (channel_id, reset_dt.isoformat()),
        )
        conn.commit()


def get_channel_reset(channel_id: int) -> Optional[datetime]:
    """讀取頻道或討論串最後一次 !reset 的時間點"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        row = conn.execute(
            "SELECT reset_at FROM channel_states WHERE channel_id = ?",
            (channel_id,),
        ).fetchone()
    if not row or not row["reset_at"]:
        return None
    return _db.parse_iso_datetime(row["reset_at"])


def clear_channel_reset(channel_id: int) -> bool:
    """清除頻道或討論串的 !reset 時間點紀錄。"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.execute(
            "DELETE FROM channel_states WHERE channel_id = ?",
            (int(channel_id),),
        )
        return cursor.rowcount > 0


def get_channel_summary(channel_id: int) -> Optional[dict]:
    """讀取指定頻道或討論串的滾動對話摘要。"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT channel_id, summary_text, covered_until_msg_id,
                   covered_until_iso, covered_msg_count, updated_at
            FROM channel_summaries WHERE channel_id = ?
            """,
            (int(channel_id),),
        ).fetchone()
    return dict(row) if row else None


def upsert_channel_summary(
    channel_id: int,
    summary_text: str,
    covered_until_msg_id: int,
    covered_until_iso: str,
    covered_msg_count: int,
) -> None:
    """新增或更新頻道滾動對話摘要。"""
    import engines.assistant_db as _db

    _db.init_db()
    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with _db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO channel_summaries (
                channel_id, summary_text, covered_until_msg_id,
                covered_until_iso, covered_msg_count, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                summary_text = excluded.summary_text,
                covered_until_msg_id = excluded.covered_until_msg_id,
                covered_until_iso = excluded.covered_until_iso,
                covered_msg_count = excluded.covered_msg_count,
                updated_at = excluded.updated_at
            """,
            (
                int(channel_id),
                str(summary_text or ""),
                int(covered_until_msg_id or 0),
                str(covered_until_iso or ""),
                int(covered_msg_count or 0),
                now_str,
            ),
        )


def delete_channel_summary(channel_id: int) -> bool:
    """刪除指定頻道或討論串的滾動對話摘要。"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.execute(
            "DELETE FROM channel_summaries WHERE channel_id = ?",
            (int(channel_id),),
        )
        return cursor.rowcount > 0


def get_runtime_config_overrides() -> dict[str, str]:
    """讀取 SQLite 中儲存的執行期動態設定覆寫（僅限白名單非機密鍵名）。"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        rows = conn.execute(
            "SELECT key, value FROM bot_runtime_config ORDER BY key ASC"
        ).fetchall()
    return {
        row["key"]: row["value"]
        for row in rows
        if row["key"] in _db.RUNTIME_CONFIG_ALLOWED_KEYS
    }


def set_runtime_config_override(key: str, value: Optional[str]) -> None:
    """新增、更新或刪除單一執行期動態設定覆寫（禁止寫入任何機密或未知鍵名）。"""
    import engines.assistant_db as _db

    if not isinstance(key, str) or key not in _db.RUNTIME_CONFIG_ALLOWED_KEYS:
        raise ValueError(f"不允許的動態設定鍵名：{key!r}")
    _db.init_db()
    with _db.get_conn() as conn:
        if value is None:
            conn.execute("DELETE FROM bot_runtime_config WHERE key = ?", (key,))
        else:
            now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                """
                INSERT INTO bot_runtime_config (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, str(value), now_str),
            )
        conn.commit()


def clear_runtime_config_overrides() -> int:
    """清除全部執行期動態設定覆寫並回傳刪除筆數。"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM bot_runtime_config")
        conn.commit()
        return max(0, int(cursor.rowcount or 0))


_CHANNEL_CONFIG_MODES: frozenset[str] = frozenset({"general", "japanese", "rpg", "disabled"})
_CHANNEL_FLAG_COLUMNS: tuple[str, ...] = (
    "enable_wiki",
    "enable_memory",
    "enable_tools",
    "enable_board_games",
    "enable_flashcard",
    "enable_voice_input",
)


def _normalize_channel_mode(mode: Optional[str]) -> str:
    clean = str(mode or "general").strip().lower()
    aliases = {
        "jp": "japanese",
        "ja": "japanese",
        "日語": "japanese",
        "日文": "japanese",
        "一般": "general",
        "chat": "general",
        "trpg": "rpg",
        "跑團": "rpg",
        "off": "disabled",
        "disable": "disabled",
        "停用": "disabled",
    }
    clean = aliases.get(clean, clean)
    return clean if clean in _CHANNEL_CONFIG_MODES else "general"


def get_channel_config(channel_id: int) -> Optional[dict]:
    """讀取單一頻道的自訂綁定與功能開關設定（使用資料庫路徑隔離快取）。"""
    import engines.assistant_db as _db

    cid = int(channel_id or 0)
    if cid <= 0:
        return None
    _db.init_db()
    db_key = str(_db.get_db_path().resolve())
    with _db._channel_config_lock:
        db_map = _db._channel_config_cache.get(db_key)
        if db_map is not None and cid in db_map:
            cached = db_map[cid]
            return dict(cached) if cached is not None else None

    with _db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT channel_id, guild_id, mode, auto_reply,
                   enable_wiki, enable_memory, enable_tools,
                   enable_board_games, enable_flashcard, enable_voice_input,
                   style_note, updated_at
            FROM channel_configs WHERE channel_id = ?
            """,
            (cid,),
        ).fetchone()
    result = dict(row) if row else None
    with _db._channel_config_lock:
        _db._channel_config_cache.setdefault(db_key, {})[cid] = dict(result) if result else None
    return result


def upsert_channel_config(
    channel_id: int,
    *,
    guild_id: Optional[int] = None,
    mode: Optional[str] = None,
    auto_reply: Optional[bool] = None,
    enable_wiki: Optional[int] = None,
    enable_memory: Optional[int] = None,
    enable_tools: Optional[int] = None,
    enable_board_games: Optional[int] = None,
    enable_flashcard: Optional[int] = None,
    enable_voice_input: Optional[int] = None,
    style_note: Optional[str] = None,
    clear_flags: tuple[str, ...] = (),
) -> dict:
    """新增或局部更新頻道綁定設定與每頻道細粒度開關（None/clear_flags 代表回歸全域預設）。"""
    import engines.assistant_db as _db

    cid = int(channel_id)
    _db.init_db()
    existing = get_channel_config(cid) or {}

    eff_guild = int(guild_id if guild_id is not None else existing.get("guild_id") or 0)
    eff_mode = _normalize_channel_mode(mode if mode is not None else existing.get("mode", "general"))
    eff_auto = (
        (1 if auto_reply else 0)
        if auto_reply is not None
        else int(existing.get("auto_reply", 1))
    )

    incoming_flags = {
        "enable_wiki": enable_wiki,
        "enable_memory": enable_memory,
        "enable_tools": enable_tools,
        "enable_board_games": enable_board_games,
        "enable_flashcard": enable_flashcard,
        "enable_voice_input": enable_voice_input,
    }
    eff_flags: dict[str, Optional[int]] = {}
    clear_set = set(clear_flags or ())
    for col in _CHANNEL_FLAG_COLUMNS:
        if col in clear_set:
            eff_flags[col] = None
        elif incoming_flags[col] is not None:
            eff_flags[col] = 1 if int(incoming_flags[col]) else 0
        else:
            eff_flags[col] = existing.get(col)

    if style_note is not None:
        eff_style = str(style_note).strip()[:300]
    else:
        eff_style = str(existing.get("style_note") or "")

    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with _db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO channel_configs (
                channel_id, guild_id, mode, auto_reply,
                enable_wiki, enable_memory, enable_tools,
                enable_board_games, enable_flashcard, enable_voice_input,
                style_note, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                guild_id = excluded.guild_id,
                mode = excluded.mode,
                auto_reply = excluded.auto_reply,
                enable_wiki = excluded.enable_wiki,
                enable_memory = excluded.enable_memory,
                enable_tools = excluded.enable_tools,
                enable_board_games = excluded.enable_board_games,
                enable_flashcard = excluded.enable_flashcard,
                enable_voice_input = excluded.enable_voice_input,
                style_note = excluded.style_note,
                updated_at = excluded.updated_at
            """,
            (
                cid,
                eff_guild,
                eff_mode,
                eff_auto,
                eff_flags["enable_wiki"],
                eff_flags["enable_memory"],
                eff_flags["enable_tools"],
                eff_flags["enable_board_games"],
                eff_flags["enable_flashcard"],
                eff_flags["enable_voice_input"],
                eff_style,
                now_str,
            ),
        )
        conn.commit()

    db_key = str(_db.get_db_path().resolve())
    with _db._channel_config_lock:
        _db._channel_config_cache.pop(db_key, None)
    return get_channel_config(cid) or {}


def delete_channel_config(channel_id: int) -> bool:
    """移除頻道自訂設定（退回 .env / !setup 預設頻道行為）。"""
    import engines.assistant_db as _db

    cid = int(channel_id or 0)
    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.execute("DELETE FROM channel_configs WHERE channel_id = ?", (cid,))
        conn.commit()
        deleted = cursor.rowcount > 0
    db_key = str(_db.get_db_path().resolve())
    with _db._channel_config_lock:
        _db._channel_config_cache.pop(db_key, None)
    return deleted


def list_channel_configs(guild_id: Optional[int] = None) -> list[dict]:
    """列出所有已自訂綁定的頻道設定。"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        if guild_id is not None and int(guild_id) > 0:
            rows = conn.execute(
                "SELECT * FROM channel_configs WHERE guild_id = ? OR guild_id = 0 ORDER BY channel_id ASC",
                (int(guild_id),),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM channel_configs ORDER BY channel_id ASC").fetchall()
    return [dict(r) for r in rows]


def get_slash_sync_hash(guild_id: int) -> Optional[str]:
    """讀取指定伺服器的斜線指令樹同步雜湊值。"""
    import engines.assistant_db as _db

    gid = int(guild_id or 0)
    if gid <= 0:
        return None
    _db.init_db()
    with _db.get_conn() as conn:
        row = conn.execute(
            "SELECT commands_hash FROM slash_sync_state WHERE guild_id = ?",
            (gid,),
        ).fetchone()
    if not row or not row["commands_hash"]:
        return None
    return str(row["commands_hash"])


def set_slash_sync_hash(guild_id: int, commands_hash: str) -> None:
    """寫入或更新指定伺服器的斜線指令樹同步雜湊值。"""
    import engines.assistant_db as _db

    gid = int(guild_id or 0)
    if gid <= 0:
        return
    _db.init_db()
    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with _db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO slash_sync_state (guild_id, commands_hash, synced_at)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                commands_hash = excluded.commands_hash,
                synced_at = excluded.synced_at
            """,
            (gid, str(commands_hash or ""), now_str),
        )
        conn.commit()


def clear_slash_sync_hash(guild_id: int) -> bool:
    """清除指定伺服器的斜線指令樹同步雜湊紀錄。"""
    import engines.assistant_db as _db

    gid = int(guild_id or 0)
    if gid <= 0:
        return False
    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.execute(
            "DELETE FROM slash_sync_state WHERE guild_id = ?",
            (gid,),
        )
        conn.commit()
        return cursor.rowcount > 0
