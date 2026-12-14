from datetime import datetime
from typing import Optional


def add_todo(content: str, user_name: str = "使用者") -> int:
    import engines.assistant_db as _db

    _db.init_db()
    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO todos (user_name, content, is_done, created_at) VALUES (?, ?, 0, ?)",
            (user_name, content.strip(), now_str),
        )
        conn.commit()
        return cursor.lastrowid


def list_todos(only_pending: bool = True) -> list[dict]:
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        if only_pending:
            cursor.execute("SELECT id, user_name, content, is_done, created_at FROM todos WHERE is_done = 0 ORDER BY id ASC")
        else:
            cursor.execute("SELECT id, user_name, content, is_done, created_at, completed_at FROM todos ORDER BY is_done ASC, id DESC")
        return [dict(row) for row in cursor.fetchall()]


def complete_todo_by_id(todo_id: int) -> Optional[dict]:
    import engines.assistant_db as _db

    _db.init_db()
    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, user_name, content FROM todos WHERE id = ? AND is_done = 0", (todo_id,))
        row = cursor.fetchone()
        if not row:
            return None
        cursor.execute("UPDATE todos SET is_done = 1, completed_at = ? WHERE id = ?", (now_str, todo_id))
        conn.commit()
        return dict(row)


def complete_todo_by_keyword(keyword: str) -> Optional[dict]:
    import engines.assistant_db as _db

    clean_kw = (keyword or "").strip()
    if not clean_kw:
        return None
    _db.init_db()
    escaped_kw = clean_kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, user_name, content FROM todos WHERE is_done = 0 AND content LIKE ? ESCAPE '\\' ORDER BY id ASC LIMIT 1",
            (f"%{escaped_kw}%",),
        )
        row = cursor.fetchone()
        if not row:
            return None
        todo_id = row["id"]
        cursor.execute("UPDATE todos SET is_done = 1, completed_at = ? WHERE id = ?", (now_str, todo_id))
        conn.commit()
        return dict(row)


def delete_todo(todo_id: int) -> bool:
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
        conn.commit()
        return cursor.rowcount > 0
