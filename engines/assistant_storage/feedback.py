from datetime import datetime, timedelta
from typing import Optional


def normalize_feedback_category(raw: Optional[str], fallback_text: str = "") -> str:
    """將使用者或 AI 傳入的分類正規化為合法回饋分類，必要時依內容關鍵字推斷。"""
    import engines.assistant_db as _db

    key = (raw or "").strip().lower()
    if key in _db.FEEDBACK_CATEGORY_ALIASES:
        return _db.FEEDBACK_CATEGORY_ALIASES[key]

    combined = f"{key} {(fallback_text or '').strip().lower()}".strip()
    if any(k in combined for k in ("wiki", "圖鑑", "黑話", "知識庫", "百科", "譯名", "條目")):
        return "wiki"
    if any(k in combined for k in ("bug", "報錯", "沒反應", "壞掉", "卡住", "閃退", "失敗", "算錯", "亂碼", "當機")):
        return "bug"
    if any(k in combined for k in ("建議", "希望", "許願", "可以加", "要不要加", "新增", "改成", "能不能")):
        return "feature"
    if any(k in combined for k in ("排版", "太長", "字太小", "按鈕", "介面", "語氣")):
        return "ux"
    return "other"


def _sanitize_feedback_jump_url(raw_url: str) -> str:
    url = str(raw_url or "").strip()
    if not url or len(url) > 300 or any(ch.isspace() for ch in url):
        return ""
    if not url.startswith(("http://", "https://")):
        return ""
    return url


def add_feedback_report(
    summary: str,
    detail: str = "",
    *,
    category: str = "other",
    source: str = "command",
    reporter_id: int = 0,
    reporter_name: str = "",
    channel_id: int = 0,
    message_jump_url: str = "",
    context_excerpt: str = "",
    cooldown_seconds: int = 0,
) -> tuple[Optional[int], str]:
    """寫入非即時回饋／建議工單（永不注入聊天 System Prompt），含 10 分鐘去重與冷卻節流。"""
    import engines.assistant_db as _db

    clean_summary = " ".join(str(summary or "").split()).strip()
    clean_detail = str(detail or "").strip()
    if not clean_summary and not clean_detail:
        return None, "empty"
    if not clean_summary:
        clean_summary = " ".join(clean_detail.split())[:100]
    if not clean_detail:
        clean_detail = clean_summary

    clean_summary = clean_summary[:120]
    clean_detail = clean_detail[:1200]
    clean_context = str(context_excerpt or "").strip()[:1200]
    clean_url = _db._sanitize_feedback_jump_url(message_jump_url)
    clean_source = str(source or "command").strip()[:32] or "command"
    clean_reporter_name = str(reporter_name or "").strip()[:80]
    norm_cat = _db.normalize_feedback_category(category, f"{clean_summary} {clean_detail}")

    _db.init_db()
    now_dt = datetime.now(_db.TZ_TAIPEI)
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    dup_cutoff = (now_dt - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")

    with _db.get_conn() as conn:
        cursor = conn.cursor()
        # 1. 同摘要 10 分鐘內去重（僅限未結案工單）
        cursor.execute(
            """
            SELECT id, summary FROM feedback_reports
            WHERE status IN ('open', 'triaged') AND created_at >= ?
            ORDER BY id DESC LIMIT 30
            """,
            (dup_cutoff,),
        )
        norm_summary = clean_summary.lower()
        for row in cursor.fetchall():
            if str(row["summary"] or "").strip().lower() == norm_summary:
                return int(row["id"]), "duplicate"

        # 2. 同使用者冷卻保護（避免短時間洗單或誤觸）
        if cooldown_seconds > 0 and reporter_id > 0:
            cd_cutoff = (now_dt - timedelta(seconds=cooldown_seconds)).strftime("%Y-%m-%d %H:%M:%S")
            recent_row = cursor.execute(
                """
                SELECT id FROM feedback_reports
                WHERE reporter_id = ? AND created_at > ?
                ORDER BY id DESC LIMIT 1
                """,
                (int(reporter_id), cd_cutoff),
            ).fetchone()
            if recent_row:
                return None, "rate_limited"

        cursor.execute(
            """
            INSERT INTO feedback_reports (
                category, summary, detail, status, source,
                reporter_id, reporter_name, channel_id,
                message_jump_url, context_excerpt, resolution_note,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, '', ?, ?)
            """,
            (
                norm_cat,
                clean_summary,
                clean_detail,
                clean_source,
                int(reporter_id or 0),
                clean_reporter_name,
                int(channel_id or 0),
                clean_url,
                clean_context,
                now_str,
                now_str,
            ),
        )
        report_id = int(cursor.lastrowid)
        from core.chat.turn_log import recent_diagnostics

        diagnostics = recent_diagnostics(_db.get_db_path(), channel_id, reporter_id)
        if diagnostics:
            cursor.execute("INSERT INTO feedback_diagnostics(report_id, snapshots) VALUES (?, ?)",
                           (report_id, diagnostics))
        conn.commit()
        return report_id, "created"


def list_feedback_reports(
    *,
    status: Optional[str] = "open",
    category: Optional[str] = None,
    limit: int = 100,
) -> list[dict]:
    """依狀態與分類查詢回饋／建議工單（最新在前）。"""
    import engines.assistant_db as _db

    _db.init_db()
    where_clauses: list[str] = []
    params: list = []

    st = (status or "").strip().lower()
    if st == "open":
        where_clauses.append("status IN ('open', 'triaged')")
    elif st in ("triaged", "resolved", "wontfix"):
        where_clauses.append("status = ?")
        params.append(st)
    # st in ("", "all") -> no status filter

    cat = (category or "").strip().lower()
    if cat in _db.FEEDBACK_CATEGORIES:
        where_clauses.append("category = ?")
        params.append(cat)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    safe_limit = max(1, min(int(limit or 100), 500))
    sql = f"""
        SELECT id, category, summary, detail, status, source,
               reporter_id, reporter_name, channel_id,
               message_jump_url, context_excerpt, resolution_note,
               created_at, updated_at
        FROM feedback_reports
        {where_sql}
        ORDER BY id DESC
        LIMIT ?
    """
    params.append(safe_limit)
    with _db.get_conn() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]


def get_feedback_report(report_id: int) -> Optional[dict]:
    """依編號取得單筆回饋／建議工單。"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT id, category, summary, detail, status, source,
                   reporter_id, reporter_name, channel_id,
                   message_jump_url, context_excerpt, resolution_note,
                   created_at, updated_at
            FROM feedback_reports
            WHERE id = ?
            """,
            (int(report_id),),
        ).fetchone()
        return dict(row) if row else None


def get_feedback_counts() -> dict[str, int]:
    """統計各狀態回饋數量。"""
    import engines.assistant_db as _db

    _db.init_db()
    counts = {st: 0 for st in _db.FEEDBACK_STATUSES}
    with _db.get_conn() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM feedback_reports GROUP BY status"
        ).fetchall()
    for row in rows:
        st = str(row["status"] or "")
        if st in counts:
            counts[st] = int(row["cnt"] or 0)
    counts["active"] = counts["open"] + counts["triaged"]
    counts["total"] = sum(counts[st] for st in _db.FEEDBACK_STATUSES)
    return counts


def update_feedback_status(
    report_id: int,
    status: str,
    resolution_note: str = "",
) -> Optional[dict]:
    """更新回饋工單狀態與處理備註，回傳更新後的資料列（找不到則回傳 None）。"""
    import engines.assistant_db as _db

    st = (status or "").strip().lower()
    if st not in _db.FEEDBACK_STATUSES:
        raise ValueError(f"不允許的回饋狀態：{status!r}")
    note = str(resolution_note or "").strip()[:500]
    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE feedback_reports
            SET status = ?, resolution_note = ?, updated_at = ?
            WHERE id = ?
            """,
            (st, note, now_str, int(report_id)),
        )
        conn.commit()
        if cursor.rowcount <= 0:
            return None
    return _db.get_feedback_report(report_id)


def delete_feedback_report(report_id: int) -> bool:
    """刪除指定編號的回饋工單。"""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM feedback_reports WHERE id = ?", (int(report_id),))
        conn.commit()
        return cursor.rowcount > 0


def format_feedback_markdown(
    reports: list[dict],
    *,
    include_reporter: bool = False,
    title: str = "使用者回饋與建議清單",
) -> str:
    """將回饋工單列表匯出為易讀的 Markdown 文件（預設隱藏回報者身分）。"""
    import engines.assistant_db as _db

    now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    status_counts = {st: 0 for st in _db.FEEDBACK_STATUSES}
    for r in reports:
        st = r.get("status", "open")
        if st in status_counts:
            status_counts[st] += 1

    lines = [
        f"# 📮 {title}",
        f"- 匯出時間：{now_str} (UTC+8) ｜ 筆數：{len(reports)}",
        (
            f"- 統計：🟡 待處理 {status_counts['open']} ｜ "
            f"🔵 已確認/排程中 {status_counts['triaged']} ｜ "
            f"✅ 已解決 {status_counts['resolved']} ｜ "
            f"⚪ 暫不處理 {status_counts['wontfix']}"
        ),
        "",
    ]
    if not reports:
        lines.append("目前沒有符合條件的回饋紀錄。")
        return "\n".join(lines)

    for r in reports:
        cat_label = _db.FEEDBACK_CATEGORY_LABELS.get(r.get("category", "other"), r.get("category", "other"))
        st_label = _db.FEEDBACK_STATUS_LABELS.get(r.get("status", "open"), r.get("status", "open"))
        lines.append(f"## #{r['id']}｜{r.get('summary', '')}")
        meta_parts = [
            f"狀態：{st_label}",
            f"分類：{cat_label}",
            f"建立：{r.get('created_at', '')}",
            f"來源：{r.get('source', 'command')}",
        ]
        if include_reporter and (r.get("reporter_name") or r.get("reporter_id")):
            meta_parts.append(f"回報者：{r.get('reporter_name', '')} (`{r.get('reporter_id', 0)}`)")
        lines.append(f"- {' ｜ '.join(meta_parts)}")
        detail = str(r.get("detail") or "").strip()
        if detail and detail != str(r.get("summary") or "").strip():
            lines.append(f"- **詳細說明**：\n  {detail.replace(chr(10), chr(10) + '  ')}")
        excerpt = str(r.get("context_excerpt") or "").strip()
        if excerpt:
            quoted = "\n".join(f"  > {ln}" for ln in excerpt.splitlines())
            lines.append(f"- **現場脈絡摘錄**：\n{quoted}")
        jump_url = str(r.get("message_jump_url") or "").strip()
        if jump_url:
            lines.append(f"- **原訊息連結**：{jump_url}")
        note = str(r.get("resolution_note") or "").strip()
        if note:
            lines.append(f"- **處理備註**：{note}")
        lines.append("")
    return "\n".join(lines)
