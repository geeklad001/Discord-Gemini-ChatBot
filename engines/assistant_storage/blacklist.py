from datetime import datetime
from typing import Optional


def _refresh_blacklist_cache() -> set[tuple[int, int]]:
    """從目前資料庫重新載入黑名單至執行緒安全快取。"""
    import engines.assistant_db as _db

    _db.init_db()
    db_key = str(_db.get_db_path())
    with _db.get_conn() as conn:
        rows = conn.execute("SELECT guild_id, user_id FROM bot_blacklist").fetchall()
    pairs = {(int(r["guild_id"] or 0), int(r["user_id"] or 0)) for r in rows}
    with _db._blacklist_lock:
        _db._blacklist_cache[db_key] = pairs
    return set(pairs)


def add_bot_blacklist(
    user_id: int,
    *,
    guild_id: int = 0,
    user_name: str = "",
    reason: str = "",
    added_by_id: int = 0,
    added_by_name: str = "",
) -> dict:
    """新增或覆寫黑名單紀錄（guild_id=0 代表全服封鎖），回傳儲存結果字典。"""
    import engines.assistant_db as _db

    try:
        uid = int(user_id)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"無效的 user_id：{user_id!r}") from exc
    if uid <= 0:
        raise ValueError("user_id 必須為正整數。")

    try:
        gid = max(0, int(guild_id or 0))
    except (TypeError, ValueError):
        gid = 0

    clean_user_name = str(user_name or "").strip()[:100]
    clean_reason = str(reason or "").strip()[:200]
    try:
        by_id = max(0, int(added_by_id or 0))
    except (TypeError, ValueError):
        by_id = 0
    clean_by_name = str(added_by_name or "").strip()[:100]
    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")

    _db.init_db()
    with _db.get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO bot_blacklist (
                guild_id, user_id, user_name, reason, added_by_id, added_by_name, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (gid, uid, clean_user_name, clean_reason, by_id, clean_by_name, now_str),
        )

    db_key = str(_db.get_db_path())
    with _db._blacklist_lock:
        if db_key in _db._blacklist_cache:
            _db._blacklist_cache[db_key].add((gid, uid))

    return {
        "guild_id": gid,
        "user_id": uid,
        "user_name": clean_user_name,
        "reason": clean_reason,
        "added_by_id": by_id,
        "added_by_name": clean_by_name,
        "created_at": now_str,
    }


def remove_bot_blacklist(user_id: int, *, guild_id: int = 0) -> bool:
    """從黑名單移除指定成員（預設移除該伺服器或 guild_id=0 全服封鎖）。"""
    import engines.assistant_db as _db

    try:
        uid = int(user_id or 0)
    except (TypeError, ValueError):
        return False
    if uid <= 0:
        return False

    try:
        gid = max(0, int(guild_id or 0))
    except (TypeError, ValueError):
        gid = 0

    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM bot_blacklist WHERE guild_id = ? AND user_id = ?",
            (gid, uid),
        )
        removed = cursor.rowcount > 0

    db_key = str(_db.get_db_path())
    with _db._blacklist_lock:
        if db_key in _db._blacklist_cache:
            _db._blacklist_cache[db_key].discard((gid, uid))

    return removed


def get_bot_blacklist_entry(user_id: int, *, guild_id: Optional[int] = None) -> Optional[dict]:
    """查詢黑名單紀錄：優先回傳 guild_id=0 全服封鎖，其次回傳指定伺服器封鎖。"""
    import engines.assistant_db as _db

    try:
        uid = int(user_id or 0)
    except (TypeError, ValueError):
        return None
    if uid <= 0:
        return None

    try:
        gid = max(0, int(guild_id or 0)) if guild_id is not None else 0
    except (TypeError, ValueError):
        gid = 0

    _db.init_db()
    with _db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT guild_id, user_id, user_name, reason, added_by_id, added_by_name, created_at
            FROM bot_blacklist
            WHERE guild_id = 0 AND user_id = ?
            """,
            (uid,),
        ).fetchone()
        if row:
            return dict(row)
        if gid > 0:
            row = conn.execute(
                """
                SELECT guild_id, user_id, user_name, reason, added_by_id, added_by_name, created_at
                FROM bot_blacklist
                WHERE guild_id = ? AND user_id = ?
                """,
                (gid, uid),
            ).fetchone()
            if row:
                return dict(row)
    return None


def is_user_blacklisted(user_id: int, *, guild_id: Optional[int] = None) -> bool:
    """以 O(1) 記憶體快取檢查使用者是否處於全服 (guild_id=0) 或該伺服器黑名單。"""
    import engines.assistant_db as _db

    try:
        uid = int(user_id or 0)
    except (TypeError, ValueError):
        return False
    if uid <= 0:
        return False

    try:
        gid = max(0, int(guild_id or 0)) if guild_id is not None else 0
    except (TypeError, ValueError):
        gid = 0

    db_key = str(_db.get_db_path())
    with _db._blacklist_lock:
        cached = _db._blacklist_cache.get(db_key)
        if cached is not None:
            return (0, uid) in cached or (gid > 0 and (gid, uid) in cached)

    pairs = _db._refresh_blacklist_cache()
    return (0, uid) in pairs or (gid > 0 and (gid, uid) in pairs)


def list_bot_blacklist(*, guild_id: Optional[int] = None, include_global: bool = True) -> list[dict]:
    """列出黑名單紀錄（可依 guild_id 篩選並決定是否包含全服 guild_id=0 項目）。"""
    import engines.assistant_db as _db

    _db.init_db()
    where_clauses: list[str] = []
    params: list[int] = []

    if guild_id is None:
        if not include_global:
            where_clauses.append("guild_id > 0")
    else:
        try:
            gid = max(0, int(guild_id))
        except (TypeError, ValueError):
            gid = 0
        if gid == 0:
            if not include_global:
                return []
            where_clauses.append("guild_id = 0")
        else:
            if include_global:
                where_clauses.append("guild_id IN (0, ?)")
                params.append(gid)
            else:
                where_clauses.append("guild_id = ?")
                params.append(gid)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    sql = f"""
        SELECT guild_id, user_id, user_name, reason, added_by_id, added_by_name, created_at
        FROM bot_blacklist
        {where_sql}
        ORDER BY guild_id ASC, created_at DESC, user_id ASC
    """
    with _db.get_conn() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]
