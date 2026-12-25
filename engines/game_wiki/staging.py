"""Pending staging queue, Git-style unified diff, approval apply, and Markdown export for Game Wiki."""

from __future__ import annotations

import difflib
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from engines import assistant_db
from engines.game_wiki.community import (
    _extract_auto_keywords_from_text,
    _split_keywords_from_title,
    add_community_wiki_entries,
    parse_community_wiki_blocks,
    replace_wiki_entry_with_community_hotfix,
)
from engines.game_wiki.constants import logger
from engines.game_wiki.loader import load_wiki_entries
from engines.game_wiki.pack import _BASE_DIR, get_active_wiki_pack, resolve_wiki_paths
from engines.game_wiki.search import search_wiki_entries

WIKI_PENDING_STATUSES: tuple[str, ...] = ("pending", "approved", "rejected", "applied_externally")
WIKI_PENDING_STATUS_LABELS: dict[str, str] = {
    "pending": "🟡 待審核",
    "approved": "✅ 已核准生效",
    "rejected": "❌ 已退回",
    "applied_externally": "📦 已離線合併",
}
WIKI_PENDING_ACTIONS: tuple[str, ...] = ("add", "import", "replace")
WIKI_PENDING_ACTION_LABELS: dict[str, str] = {
    "add": "➕ 新增詞條",
    "import": "📥 批次匯入",
    "replace": "📝 勘誤修正",
}
MAX_PENDING_SUBMISSIONS = 200

_initialized_staging_dbs: set[str] = set()
_staging_lock = threading.Lock()
_APPROVE_LOCK = threading.Lock()

_SENTENCE_BREAK_RE = re.compile(r"(?<=[。！？；])\s*")
_KW_SPLIT_RE = re.compile(r"[,，/、|｜;；]+")


def init_wiki_staging_tables() -> None:
    """初始化 Wiki 待審提案佇列資料表（依目前 DB_NAME 動態判斷，每個資料庫僅執行一次）。"""
    db_key = str(assistant_db.get_db_path())
    with _staging_lock:
        if db_key in _initialized_staging_dbs:
            return
        assistant_db.init_db()
        with assistant_db.get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wiki_pending_submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_type TEXT NOT NULL,
                    target_entry_id TEXT NOT NULL DEFAULT '',
                    target_entry_name TEXT NOT NULL DEFAULT '',
                    target_source_file TEXT NOT NULL DEFAULT '',
                    original_body TEXT NOT NULL DEFAULT '',
                    proposed_title TEXT NOT NULL DEFAULT '',
                    proposed_keywords TEXT NOT NULL DEFAULT '',
                    proposed_body TEXT NOT NULL,
                    reason_or_source TEXT NOT NULL DEFAULT '',
                    diff_text TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    submitter_id INTEGER NOT NULL DEFAULT 0,
                    submitter_name TEXT NOT NULL DEFAULT '',
                    channel_id INTEGER NOT NULL DEFAULT 0,
                    message_jump_url TEXT NOT NULL DEFAULT '',
                    reviewer_id INTEGER,
                    reviewer_name TEXT NOT NULL DEFAULT '',
                    review_note TEXT NOT NULL DEFAULT '',
                    applied_entry_ids TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_wiki_pending_status
                ON wiki_pending_submissions(status, id)
                """
            )
        _initialized_staging_dbs.add(db_key)


def _split_diff_lines(text: str) -> list[str]:
    """將文字依換行拆解，並將超過 100 字的長段落依中文句讀斷行，提升 Diff 可讀性。"""
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    result: list[str] = []
    for raw_line in normalized.split("\n"):
        if len(raw_line) > 100:
            parts = [p for p in _SENTENCE_BREAK_RE.split(raw_line) if p != ""]
            if parts:
                result.extend(parts)
            else:
                result.append(raw_line)
        else:
            result.append(raw_line)
    while result and result[-1] == "":
        result.pop()
    return result


def _count_diff_changes(diff_text: str) -> tuple[int, int]:
    added = 0
    removed = 0
    for ln in str(diff_text or "").splitlines():
        if ln.startswith("+") and not ln.startswith("+++"):
            added += 1
        elif ln.startswith("-") and not ln.startswith("---"):
            removed += 1
    return added, removed


def generate_wiki_unified_diff(
    old_text: str,
    new_text: str,
    *,
    old_label: str = "現行條目",
    new_label: str = "待審提案",
) -> tuple[str, int, int]:
    """產生 Git-style Unified Diff 字串與增減行數統計 `(diff_str, added_count, removed_count)`。"""
    new_lines = _split_diff_lines(new_text)
    if not (old_text or "").strip():
        if not new_lines:
            return "", 0, 0
        lines = [
            "--- (無現行條目)",
            f"+++ {new_label}",
            f"@@ +1,{len(new_lines)} @@",
            *[f"+{ln}" for ln in new_lines],
        ]
        return "\n".join(lines), len(new_lines), 0

    old_lines = _split_diff_lines(old_text)
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=old_label,
            tofile=new_label,
            lineterm="",
            n=2,
        )
    )
    diff_str = "\n".join(diff_lines)
    added_count, removed_count = _count_diff_changes(diff_str)
    return diff_str, added_count, removed_count


def _resolve_target_entry(target_key: str) -> Optional[dict]:
    """依精準條目 ID 或關鍵字檢索定位既有知識庫條目（略過已被取代之舊條目）。"""
    q = (target_key or "").strip()
    if not q:
        return None
    entries = load_wiki_entries()
    q_lower = q.lower()
    for entry in entries:
        if entry.get("superseded_by"):
            continue
        if str(entry.get("id") or "").lower() == q_lower:
            return entry

    res = search_wiki_entries(
        q,
        max_slang=3,
        max_lore=3,
        expand_lightrag=False,
        allow_bare_chapter_disambig=False,
    )
    ranked = res.get("ranked_hits") or []
    for candidate in ranked:
        if not candidate.get("superseded_by"):
            return candidate
    return None


def _sanitize_jump_url(raw_url: str) -> str:
    url = str(raw_url or "").strip()
    if not url or len(url) > 300 or any(ch.isspace() for ch in url):
        return ""
    if not url.startswith(("http://", "https://")):
        return ""
    return url


def _split_keywords(raw: str) -> list[str]:
    if not raw:
        return []
    tokens: list[str] = []
    seen: set[str] = set()
    for part in _KW_SPLIT_RE.split(str(raw)):
        cleaned = part.strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            tokens.append(cleaned)
    return tokens


def _enrich_submission_row(row_dict: dict) -> dict:
    added, removed = _count_diff_changes(row_dict.get("diff_text", ""))
    row_dict["added_lines"] = added
    row_dict["removed_lines"] = removed
    return row_dict


def count_wiki_pending_submissions(status: str = "pending") -> int:
    """統計指定狀態（或 `all`）的待審提案筆數。"""
    init_wiki_staging_tables()
    st = (status or "").strip().lower()
    with assistant_db.get_conn() as conn:
        if st and st != "all":
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM wiki_pending_submissions WHERE status = ?",
                (st,),
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM wiki_pending_submissions").fetchone()
    return int(row["cnt"] or 0) if row else 0


def get_wiki_pending_submission(sub_id: int) -> Optional[dict]:
    """依提案編號讀取單筆待審提案。"""
    init_wiki_staging_tables()
    with assistant_db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM wiki_pending_submissions WHERE id = ?",
            (int(sub_id),),
        ).fetchone()
    return _enrich_submission_row(dict(row)) if row else None


def list_wiki_pending_submissions(status: str = "pending", limit: int = 50) -> list[dict]:
    """列出知識庫待審提案（`pending` 預設按編號由舊到新排隊，其餘依最新建立在前）。"""
    init_wiki_staging_tables()
    st = (status or "").strip().lower()
    safe_limit = max(1, min(int(limit or 50), 500))
    params: list = []
    where_sql = ""
    if st and st != "all":
        where_sql = "WHERE status = ?"
        params.append(st)
    order_sql = "ORDER BY id ASC" if st == "pending" else "ORDER BY id DESC"
    params.append(safe_limit)
    with assistant_db.get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM wiki_pending_submissions {where_sql} {order_sql} LIMIT ?",
            tuple(params),
        ).fetchall()
    return [_enrich_submission_row(dict(r)) for r in rows]


def create_wiki_pending_submission(
    *,
    action_type: str,
    proposed_body: str,
    target_entry_id: str = "",
    target_query: str = "",
    proposed_title: str = "",
    proposed_keywords: str = "",
    reason_or_source: str = "",
    submitter_id: int = 0,
    submitter_name: str = "",
    channel_id: int = 0,
    message_jump_url: str = "",
) -> dict:
    """建立一筆 Wiki 待審提案寫入 SQLite 暫存佇列，並自動計算 Git-style Diff。"""
    act = (action_type or "").strip().lower()
    if act not in WIKI_PENDING_ACTIONS:
        raise ValueError(f"不支援的提案類型：{action_type!r}")

    clean_body = str(proposed_body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean_body:
        raise ValueError("提案內容不可為空。")

    init_wiki_staging_tables()
    if count_wiki_pending_submissions("pending") >= MAX_PENDING_SUBMISSIONS:
        raise ValueError(f"待審核提案佇列已達上限 {MAX_PENDING_SUBMISSIONS} 筆，請通知管理員先行審核或匯出清理。")

    clean_title = " ".join(str(proposed_title or "").split()).strip()[:120]
    clean_keywords = " ".join(str(proposed_keywords or "").split()).strip()[:300]
    clean_reason = " ".join(str(reason_or_source or "").split()).strip()[:300]
    clean_submitter_name = " ".join(str(submitter_name or "").split()).strip()[:80]
    clean_jump_url = _sanitize_jump_url(message_jump_url)

    resolved_target_id = ""
    resolved_target_name = ""
    resolved_source_file = ""
    original_body = ""

    if act == "replace":
        lookup_key = (target_entry_id or target_query or "").strip()
        target_entry = _resolve_target_entry(lookup_key)
        if target_entry is None:
            raise ValueError(f"找不到與「{lookup_key}」相符的既有知識庫條目，請先確認條目 ID 或關鍵字。")
        resolved_target_id = str(target_entry.get("id") or "")
        resolved_target_name = str(target_entry.get("name_zh") or resolved_target_id)
        resolved_source_file = str(target_entry.get("source_file") or "")
        original_body = str(target_entry.get("body") or "").strip()
        if not clean_title:
            clean_title = resolved_target_name
        old_label = (
            f"{resolved_target_id} ({resolved_source_file})" if resolved_source_file else resolved_target_id
        )
        diff_text, added_cnt, removed_cnt = generate_wiki_unified_diff(
            original_body,
            clean_body,
            old_label=old_label,
            new_label="待審提案",
        )
    else:
        new_label = clean_title or ("批次匯入提案" if act == "import" else "新增詞條提案")
        diff_text, added_cnt, removed_cnt = generate_wiki_unified_diff(
            "",
            clean_body,
            new_label=new_label,
        )

    now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO wiki_pending_submissions (
                action_type, target_entry_id, target_entry_name, target_source_file,
                original_body, proposed_title, proposed_keywords, proposed_body,
                reason_or_source, diff_text, status,
                submitter_id, submitter_name, channel_id, message_jump_url,
                reviewer_id, reviewer_name, review_note, applied_entry_ids,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, NULL, '', '', '', ?, ?)
            """,
            (
                act,
                resolved_target_id,
                resolved_target_name,
                resolved_source_file,
                original_body,
                clean_title,
                clean_keywords,
                clean_body,
                clean_reason,
                diff_text,
                int(submitter_id or 0),
                clean_submitter_name,
                int(channel_id or 0),
                clean_jump_url,
                now_str,
                now_str,
            ),
        )
        sub_id = int(cursor.lastrowid)

    created = get_wiki_pending_submission(sub_id)
    if created is not None:
        created["added_lines"] = added_cnt
        created["removed_lines"] = removed_cnt
        return created
    return {
        "id": sub_id,
        "action_type": act,
        "target_entry_id": resolved_target_id,
        "target_entry_name": resolved_target_name,
        "target_source_file": resolved_source_file,
        "original_body": original_body,
        "proposed_title": clean_title,
        "proposed_keywords": clean_keywords,
        "proposed_body": clean_body,
        "reason_or_source": clean_reason,
        "diff_text": diff_text,
        "status": "pending",
        "submitter_id": int(submitter_id or 0),
        "submitter_name": clean_submitter_name,
        "channel_id": int(channel_id or 0),
        "message_jump_url": clean_jump_url,
        "reviewer_id": None,
        "reviewer_name": "",
        "review_note": "",
        "applied_entry_ids": "",
        "created_at": now_str,
        "updated_at": now_str,
        "added_lines": added_cnt,
        "removed_lines": removed_cnt,
    }


def update_wiki_pending_status(
    sub_id: int,
    status: str,
    *,
    reviewer_id: Optional[int] = None,
    reviewer_name: str = "",
    review_note: str = "",
    applied_entry_ids: str = "",
) -> Optional[dict]:
    """更新待審提案狀態與審核紀錄，回傳更新後的資料列（找不到則回傳 None）。"""
    st = (status or "").strip().lower()
    if st not in WIKI_PENDING_STATUSES:
        raise ValueError(f"不允許的待審狀態：{status!r}")

    init_wiki_staging_tables()
    now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    clean_reviewer_name = " ".join(str(reviewer_name or "").split()).strip()[:80]
    clean_note = str(review_note or "").strip()[:500]
    clean_applied_ids = str(applied_entry_ids or "").strip()[:300]
    rev_id = int(reviewer_id) if reviewer_id is not None else None

    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        where_clause = "WHERE id = ? AND status = 'pending'" if st == "rejected" else "WHERE id = ?"
        cursor.execute(
            f"""
            UPDATE wiki_pending_submissions
            SET status = ?, reviewer_id = ?, reviewer_name = ?,
                review_note = ?, applied_entry_ids = ?, updated_at = ?
            {where_clause}
            """,
            (st, rev_id, clean_reviewer_name, clean_note, clean_applied_ids, now_str, int(sub_id)),
        )
        if cursor.rowcount <= 0:
            return None
    return get_wiki_pending_submission(sub_id)


def approve_wiki_pending_submission(
    sub_id: int,
    *,
    reviewer_id: Optional[int] = None,
    reviewer_name: str = "",
    review_note: str = "",
    override_body: Optional[str] = None,
    override_title: Optional[str] = None,
    override_keywords: Optional[str] = None,
) -> dict:
    """核准待審提案並套用至 `community_contributions.md`（自動觸發熱重載），同時更新 SQLite 狀態。"""
    def _restore_pending() -> None:
        try:
            rb_now = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
            with assistant_db.get_conn() as conn:
                conn.execute(
                    """
                    UPDATE wiki_pending_submissions
                    SET status = 'pending', updated_at = ?
                    WHERE id = ? AND status = 'approving'
                    """,
                    (rb_now, int(sub_id)),
                )
        except Exception as rb_exc:
            logger.error(f"回滾 Wiki 提案 #{sub_id} 狀態失敗: {rb_exc}", exc_info=True)

    with _APPROVE_LOCK:
        init_wiki_staging_tables()
        sub = get_wiki_pending_submission(sub_id)
        if sub is None:
            return {"success": False, "error": f"找不到待審提案 #{sub_id}。"}
        if sub.get("status") != "pending":
            return {"success": False, "error": f"提案 #{sub_id} 目前狀態為「{sub.get('status')}」，無法重複核准。"}

        final_body = (override_body if override_body is not None else sub.get("proposed_body") or "").strip()
        final_title = (override_title if override_title is not None else sub.get("proposed_title") or "").strip()
        final_keywords = (override_keywords if override_keywords is not None else sub.get("proposed_keywords") or "").strip()
        if not final_body:
            return {"success": False, "error": "提案內容不可為空。"}

        claim_now = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
        with assistant_db.get_conn() as conn:
            cursor = conn.execute(
                """
                UPDATE wiki_pending_submissions
                SET status = 'approving', updated_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (claim_now, int(sub_id)),
            )
            if cursor.rowcount != 1:
                row = conn.execute(
                    "SELECT status FROM wiki_pending_submissions WHERE id = ?",
                    (int(sub_id),),
                ).fetchone()
                cur_status = row["status"] if row else "unknown"
                return {"success": False, "error": f"提案 #{sub_id} 目前狀態為「{cur_status}」，無法重複核准。"}

        author_tag = sub.get("submitter_name") or "群友"
        act = sub.get("action_type")

        try:
            if act == "replace":
                res = replace_wiki_entry_with_community_hotfix(
                    sub["target_entry_id"],
                    final_body,
                    author_name=author_tag,
                )
                if not res.get("success"):
                    _restore_pending()
                    return {"success": False, "error": res.get("error", "套用知識庫勘誤失敗。")}
                applied_entries = [res["new_entry"]]
            else:
                if final_title and "【" not in final_body:
                    main_title, title_kws = _split_keywords_from_title(final_title)
                    kw_list: list[str] = []
                    seen_kw: set[str] = set()
                    for kw in _split_keywords(final_keywords) + title_kws + _extract_auto_keywords_from_text(
                        final_body, max_kws=25
                    ):
                        kl = kw.lower()
                        if kl not in seen_kw:
                            seen_kw.add(kl)
                            kw_list.append(kw)
                    entry_dict: dict = {
                        "name_zh": main_title,
                        "keywords": kw_list or [main_title],
                        "body": final_body,
                    }
                    if sub.get("reason_or_source"):
                        entry_dict["source"] = f"群友補充 ({author_tag})｜{sub['reason_or_source']}"
                    entries_to_add = [entry_dict]
                else:
                    entries_to_add = parse_community_wiki_blocks(final_body, default_title=final_title)
                    if not entries_to_add:
                        _restore_pending()
                        return {"success": False, "error": "無法解析提案內容為有效的知識庫條目。"}
                    extra_kws = _split_keywords(final_keywords)
                    if extra_kws:
                        for item in entries_to_add:
                            cur_kws = list(item.get("keywords") or [])
                            seen_l = {k.lower() for k in cur_kws}
                            for ek in extra_kws:
                                if ek.lower() not in seen_l:
                                    seen_l.add(ek.lower())
                                    cur_kws.append(ek)
                            item["keywords"] = cur_kws

                applied_entries = add_community_wiki_entries(entries_to_add, author_name=author_tag)

            applied_ids_str = ",".join(str(e["id"]) for e in applied_entries if e.get("id"))
            done_now = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
            clean_reviewer_name = " ".join(str(reviewer_name or "").split()).strip()[:80]
            clean_note = str(review_note or "").strip()[:500]
            clean_applied_ids = str(applied_ids_str or "").strip()[:300]
            rev_id = int(reviewer_id) if reviewer_id is not None else None
            with assistant_db.get_conn() as conn:
                upd_cur = conn.execute(
                    """
                    UPDATE wiki_pending_submissions
                    SET status = 'approved', reviewer_id = ?, reviewer_name = ?,
                        review_note = ?, applied_entry_ids = ?, updated_at = ?
                    WHERE id = ? AND status = 'approving'
                    """,
                    (rev_id, clean_reviewer_name, clean_note, clean_applied_ids, done_now, int(sub_id)),
                )
                if upd_cur.rowcount != 1:
                    raise RuntimeError(f"無法將提案 #{sub_id} 更新為 approved。")
            updated = get_wiki_pending_submission(sub_id)
        except ValueError as exc:
            _restore_pending()
            return {"success": False, "error": str(exc)}
        except Exception as exc:
            logger.error(f"核准 Wiki 提案 #{sub_id} 寫入失敗: {exc}", exc_info=True)
            _restore_pending()
            raise

        return {
            "success": True,
            "submission": updated,
            "applied_entries": applied_entries,
        }


def _safe_markdown_fence(text: str, lang: str = "") -> str:
    """挑選不與內文衝突的圍欄（至少 3 個反引號）包覆區塊。"""
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}{lang}\n{text}\n{fence}"


def _format_source_display_path(entries_dir: Path, filename: str) -> str:
    """組合相對於專案或知識庫目錄的乾淨檔案顯示路徑，避免寫死 data/game_wiki。"""
    if not filename:
        return "（未知來源檔）"
    try:
        rel_dir = entries_dir.resolve().relative_to(_BASE_DIR.resolve()).as_posix()
        return f"{rel_dir}/{filename}"
    except ValueError:
        return f"{entries_dir.name}/{filename}" if entries_dir.name else filename


def format_wiki_pending_markdown(
    submissions: list[dict],
    *,
    title: Optional[str] = None,
) -> str:
    """將 Wiki 待審提案清單匯出為含 Git Diff 與原始全文的 Markdown 審閱報告。"""
    pack = get_active_wiki_pack()
    paths = resolve_wiki_paths()
    entries_dir: Path = paths["entries_dir"]
    comm_path: Path = paths["community_wiki_path"]

    icon = str(pack.get("icon") or "📚").strip()
    pack_title = str(pack.get("display_title") or pack.get("pack_name") or "社群知識庫").strip()
    resolved_title = title if title is not None else (
        f"{pack_title} Wiki 待審提案清單"
        if pack_title and pack_title != "社群知識庫"
        else "社群知識庫待審提案清單"
    )

    now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"# {icon} {resolved_title}",
        f"- 匯出時間：{now_str} (UTC+8) ｜ 筆數：{len(submissions)}",
        "",
    ]
    if not submissions:
        lines.append("目前沒有符合條件的待審提案。")
        return "\n".join(lines)

    for sub in submissions:
        act = sub.get("action_type", "add")
        act_label = WIKI_PENDING_ACTION_LABELS.get(act, act)
        st = sub.get("status", "pending")
        st_label = WIKI_PENDING_STATUS_LABELS.get(st, st)
        heading_subject = sub.get("target_entry_name") or sub.get("proposed_title") or f"提案 {sub['id']}"
        lines.append(f"## #{sub['id']}｜{act_label}｜{heading_subject}")
        lines.append(f"- **狀態**：{st_label} (`{st}`) ｜ **動作**：`{act}`")
        if sub.get("target_entry_id"):
            src_file = sub.get("target_source_file") or ""
            src_disp = _format_source_display_path(entries_dir, src_file) if src_file else "（未知來源檔）"
            lines.append(f"- **目標條目**：`{sub['target_entry_id']}`（來源檔：`{src_disp}`）")
        else:
            comm_disp = _format_source_display_path(entries_dir, comm_path.name)
            lines.append(f"- **目標檔案**：`{comm_disp}`")
        if sub.get("proposed_title"):
            lines.append(f"- **提案標題**：{sub['proposed_title']}")
        if sub.get("proposed_keywords"):
            lines.append(f"- **提案關鍵字**：{sub['proposed_keywords']}")
        if sub.get("reason_or_source"):
            lines.append(f"- **理由／佐證來源**：{sub['reason_or_source']}")
        submitter_name = sub.get("submitter_name") or "未知成員"
        submitter_id = sub.get("submitter_id") or 0
        lines.append(f"- **投稿者**：{submitter_name} (`{submitter_id}`) ｜ **建立時間**：{sub.get('created_at', '')}")
        if sub.get("message_jump_url"):
            lines.append(f"- **原訊息連結**：{sub['message_jump_url']}")
        if sub.get("reviewer_name") or sub.get("review_note") or sub.get("applied_entry_ids"):
            rev = sub.get("reviewer_name") or "管理員"
            note = sub.get("review_note") or "—"
            app_ids = sub.get("applied_entry_ids") or "—"
            lines.append(f"- **審核紀錄**：{rev} ｜ 備註：{note} ｜ 套用條目：`{app_ids}`")

        diff_text = (sub.get("diff_text") or "").strip()
        if diff_text:
            added, removed = _count_diff_changes(diff_text)
            lines.append(f"\n### Git Diff 預覽 (`+{added} / -{removed}`)")
            lines.append(_safe_markdown_fence(diff_text, "diff"))

        raw_body = (sub.get("proposed_body") or "").strip()
        if raw_body:
            lines.append("\n### 提案原始全文")
            lines.append(_safe_markdown_fence(raw_body, "markdown"))
        lines.append("")

    return "\n".join(lines)
