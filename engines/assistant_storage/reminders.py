import calendar
import re
from datetime import datetime, timedelta
from typing import Optional

_EVERY_INTERVAL_RE = re.compile(r"^(?:every\s*[:=]?\s*)?(\d+)\s*(m|min|minutes?|h|hr|hours?|d|days?)$", re.IGNORECASE)


def parse_recurrence_spec(spec: Optional[str]) -> Optional[str]:
    """Normalize recurrence specs into canonical rules: daily, weekdays, weekly, monthly, every:<N><m|h|d>."""
    if not spec:
        return None
    raw = str(spec).strip().lower()
    if not raw or raw in ("none", "off", "once", "單次"):
        return None
    aliases = {
        "daily": "daily",
        "everyday": "daily",
        "每日": "daily",
        "每天": "daily",
        "天天": "daily",
        "weekdays": "weekdays",
        "weekday": "weekdays",
        "workdays": "weekdays",
        "平日": "weekdays",
        "工作日": "weekdays",
        "weekly": "weekly",
        "每週": "weekly",
        "每周": "weekly",
        "monthly": "monthly",
        "每月": "monthly",
    }
    if raw in aliases:
        return aliases[raw]
    m = _EVERY_INTERVAL_RE.match(raw)
    if m:
        amount = int(m.group(1))
        unit = m.group(2)[0].lower()
        if amount <= 0:
            return None
        if unit == "m":
            amount = max(5, amount)
        return f"every:{amount}{unit}"
    return None


def compute_next_recurrence(
    current_dt: datetime,
    rule: str,
    now: Optional[datetime] = None,
) -> Optional[datetime]:
    """Compute the next recurrence datetime strictly after now (and at least 1 step after current_dt)."""
    import engines.assistant_db as _db

    norm = parse_recurrence_spec(rule)
    if not norm:
        return None

    tz_now = now or datetime.now(_db.TZ_TAIPEI)
    if current_dt.tzinfo is None:
        current_dt = current_dt.replace(tzinfo=_db.TZ_TAIPEI)
    if tz_now.tzinfo is None:
        tz_now = tz_now.replace(tzinfo=_db.TZ_TAIPEI)

    def _step(dt: datetime) -> Optional[datetime]:
        if norm == "daily":
            return dt + timedelta(days=1)
        if norm == "weekly":
            return dt + timedelta(days=7)
        if norm == "weekdays":
            nxt = dt + timedelta(days=1)
            while nxt.weekday() >= 5:
                nxt += timedelta(days=1)
            return nxt
        if norm == "monthly":
            year = dt.year
            month = dt.month + 1
            if month > 12:
                month = 1
                year += 1
            last_day = calendar.monthrange(year, month)[1]
            return dt.replace(year=year, month=month, day=min(dt.day, last_day))
        if norm.startswith("every:"):
            val = norm[6:]
            num = int(val[:-1])
            unit = val[-1]
            if unit == "m":
                return dt + timedelta(minutes=num)
            if unit == "h":
                return dt + timedelta(hours=num)
            if unit == "d":
                return dt + timedelta(days=num)
        return None

    nxt = _step(current_dt)
    if nxt is None:
        return None
    guard = 0
    while nxt <= tz_now and guard < 400:
        nxt = _step(nxt)
        if nxt is None:
            return None
        guard += 1
    return nxt


def add_reminder(
    channel_id: int,
    user_id: int,
    user_name: str,
    remind_at_iso: str,
    content: str,
    *,
    recurrence_rule: str = "",
) -> int:
    """新增定時提醒（支援可選週期規則）。remind_at_iso 應為 ISO 8601 或 YYYY-MM-DD HH:MM:SS 格式。"""
    import engines.assistant_db as _db

    _db.init_db()
    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    norm_rule = parse_recurrence_spec(recurrence_rule) or ""
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """INSERT INTO reminders
               (channel_id, user_id, user_name, remind_at, content, is_sent, created_at, recurrence_rule, is_active)
               VALUES (?, ?, ?, ?, ?, 0, ?, ?, 1)""",
            (channel_id, user_id, user_name, remind_at_iso.strip(), content.strip(), now_str, norm_rule),
        )
        conn.commit()
        return cursor.lastrowid


def parse_iso_datetime(dt_str: str) -> Optional[datetime]:
    """彈性解析時間字串為帶台北時區的 datetime"""
    import engines.assistant_db as _db

    dt_str = dt_str.strip()
    try:
        dt = datetime.fromisoformat(dt_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_db.TZ_TAIPEI)
        return dt
    except Exception:
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            dt = datetime.strptime(dt_str, fmt)
            return dt.replace(tzinfo=_db.TZ_TAIPEI)
        except Exception:
            pass
    return None


def get_pending_due_reminders() -> list[dict]:
    """取得所有已到達提醒時間且尚未發送的項目"""
    import engines.assistant_db as _db

    _db.init_db()
    now = datetime.now(_db.TZ_TAIPEI)
    due_items = []
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT id, channel_id, user_id, user_name, remind_at, content,
                      COALESCE(recurrence_rule, '') AS recurrence_rule,
                      COALESCE(is_active, 1) AS is_active
               FROM reminders
               WHERE is_sent = 0 AND COALESCE(is_active, 1) = 1"""
        )
        for row in cursor.fetchall():
            item = dict(row)
            remind_dt = _db.parse_iso_datetime(item["remind_at"])
            if remind_dt and remind_dt <= now:
                due_items.append(item)
    return due_items


def mark_reminder_failed(reminder_id: int, remind_at: str) -> bool:
    """停用未送達的排程，保留原時間及 is_sent=0，避免改到已推進的提醒。"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        return conn.execute(
            """UPDATE reminders SET is_active = 0
               WHERE id = ? AND remind_at = ? AND is_sent = 0 AND COALESCE(is_active, 1) = 1""",
            (reminder_id, remind_at),
        ).rowcount > 0


def mark_reminder_sent(reminder_id: int) -> bool:
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE reminders SET is_sent = 1 WHERE id = ? AND is_sent = 0", (reminder_id,))
        conn.commit()
        return cursor.rowcount > 0


def advance_or_complete_reminder(reminder_id: int) -> dict:
    """
    If reminder has an active recurrence_rule, compute next trigger time and keep is_sent = 0;
    otherwise mark is_sent = 1. Returns status dict.
    """
    import engines.assistant_db as _db

    _db.init_db()
    now = datetime.now(_db.TZ_TAIPEI)
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        row = cursor.execute(
            """SELECT id, remind_at, COALESCE(recurrence_rule, '') AS recurrence_rule,
                      COALESCE(is_active, 1) AS is_active, is_sent
               FROM reminders WHERE id = ?""",
            (int(reminder_id),),
        ).fetchone()
        if not row:
            return {"updated": False, "recurring": False, "next_remind_at": ""}

        rule = (row["recurrence_rule"] or "").strip()
        is_active = bool(row["is_active"])
        if rule and is_active and not row["is_sent"]:
            cur_dt = _db.parse_iso_datetime(row["remind_at"]) or now
            nxt_dt = compute_next_recurrence(cur_dt, rule, now=now)
            if nxt_dt is not None:
                nxt_iso = nxt_dt.isoformat()
                cursor.execute(
                    "UPDATE reminders SET remind_at = ?, is_sent = 0 WHERE id = ?",
                    (nxt_iso, int(reminder_id)),
                )
                conn.commit()
                return {"updated": True, "recurring": True, "next_remind_at": nxt_iso, "rule": rule}

        cursor.execute("UPDATE reminders SET is_sent = 1 WHERE id = ? AND is_sent = 0", (int(reminder_id),))
        conn.commit()
        return {"updated": cursor.rowcount > 0, "recurring": False, "next_remind_at": "", "rule": rule}


def snooze_reminder(
    reminder_id: int,
    minutes: int,
    *,
    user_id: Optional[int] = None,
    channel_id: Optional[int] = None,
    user_name: str = "",
) -> Optional[int]:
    """Create a one-shot snoozed reminder for `now + minutes` without altering the recurring schedule."""
    import engines.assistant_db as _db

    _db.init_db()
    safe_mins = max(1, min(1440, int(minutes or 15)))
    with _db.get_conn() as conn:
        row = conn.execute(
            "SELECT channel_id, user_id, user_name, content FROM reminders WHERE id = ?",
            (int(reminder_id),),
        ).fetchone()
    if not row:
        return None
    target_dt = datetime.now(_db.TZ_TAIPEI) + timedelta(minutes=safe_mins)
    return add_reminder(
        channel_id=int(channel_id or row["channel_id"]),
        user_id=int(user_id or row["user_id"]),
        user_name=user_name or row["user_name"] or "成員",
        remind_at_iso=target_dt.isoformat(),
        content=row["content"],
        recurrence_rule="",
    )


def stop_recurring_reminder(
    reminder_id: int,
    user_id: Optional[int] = None,
    *,
    enable_japanese_mode: Optional[bool] = None,
    is_admin: bool = False,
) -> tuple[bool, str]:
    """Stop a recurring reminder (preserving creator permission check in community mode)."""
    import engines.assistant_db as _db

    _db.init_db()
    is_jp_mode = (
        bool(enable_japanese_mode)
        if enable_japanese_mode is not None
        else _db.get_effective_bool_setting("enable_japanese_mode", "ENABLE_JAPANESE_MODE", default=True)
    )
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        row = cursor.execute(
            """SELECT id, user_id, user_name, content, is_sent,
                      COALESCE(recurrence_rule, '') AS recurrence_rule,
                      COALESCE(is_active, 1) AS is_active
               FROM reminders WHERE id = ?""",
            (int(reminder_id),),
        ).fetchone()
        if not row or row["is_sent"] or not row["is_active"]:
            return False, "這筆週期提醒已經停止或不存在。"
        if not is_jp_mode and not is_admin and user_id and row["user_id"] != user_id:
            return False, f"權限不足：該提醒是由 {row['user_name']} 建立的，僅限本人或管理員停止。"
        cursor.execute(
            "UPDATE reminders SET is_active = 0, is_sent = 1 WHERE id = ?",
            (int(reminder_id),),
        )
        conn.commit()
        return True, row["content"]


def cancel_reminder(
    reminder_id: int,
    user_id: Optional[int] = None,
    *,
    enable_japanese_mode: Optional[bool] = None,
) -> tuple[bool, str]:
    """取消尚未發送的提醒事項（社群模式下驗證是否為本人建立）"""
    import engines.assistant_db as _db

    _db.init_db()
    is_jp_mode = (
        bool(enable_japanese_mode)
        if enable_japanese_mode is not None
        else _db.get_effective_bool_setting("enable_japanese_mode", "ENABLE_JAPANESE_MODE", default=True)
    )
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, user_id, user_name, content, is_sent FROM reminders WHERE id = ?", (reminder_id,))
        row = cursor.fetchone()
        if not row or row["is_sent"]:
            return False, "找不到該筆尚未觸發的提醒事項。"
        if not is_jp_mode and user_id and row["user_id"] != user_id:
            return False, f"權限不足：該提醒是由 {row['user_name']} 建立的，僅限本人取消。"
        cursor.execute("UPDATE reminders SET is_sent = 1, is_active = 0 WHERE id = ?", (reminder_id,))
        conn.commit()
        return True, row["content"]


def list_upcoming_reminders() -> list[dict]:
    """列出未來尚未觸發的提醒事項（依解析後時間先後排序）"""
    import engines.assistant_db as _db

    _db.init_db()
    now = datetime.now(_db.TZ_TAIPEI)
    upcoming_with_dt: list[tuple[datetime, dict]] = []
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT id, channel_id, user_id, user_name, remind_at, content,
                      COALESCE(recurrence_rule, '') AS recurrence_rule,
                      COALESCE(is_active, 1) AS is_active
               FROM reminders
               WHERE is_sent = 0 AND COALESCE(is_active, 1) = 1"""
        )
        for row in cursor.fetchall():
            item = dict(row)
            remind_dt = _db.parse_iso_datetime(item["remind_at"])
            if remind_dt and remind_dt > now:
                upcoming_with_dt.append((remind_dt, item))
    upcoming_with_dt.sort(key=lambda pair: pair[0])
    return [item for _, item in upcoming_with_dt]
