import contextlib
import contextvars
import os
import re
import sqlite3
import threading
from datetime import timedelta, timezone
from pathlib import Path
from typing import Optional

import discord

from core.config import RUNTIME_CONFIG_ALLOWED_KEYS as RUNTIME_CONFIG_ALLOWED_KEYS
from core.config import get_effective_bool_setting as get_effective_bool_setting

# 台灣時區 (UTC+8)
TZ_TAIPEI = timezone(timedelta(hours=8))
DB_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR = DB_DIR
IMPORTS_DIR = DATA_DIR / "imports"
MEDIA_DIR = DATA_DIR / "media"
_initialized_dbs: set[str] = set()
_init_lock = threading.Lock()
_blacklist_lock = threading.Lock()
_blacklist_cache: dict[str, set[tuple[int, int]]] = {}
_channel_config_lock = threading.RLock()
_channel_config_cache: dict[str, dict[int, Optional[dict]]] = {}

MEMORY_SCOPE_SHARED = "shared"
MEMORY_SCOPE_PERSONAL = "personal"
PERSONAL_MEMORY_BLOCK_MARKER = "【⭐ 當前發言者（"
MAX_PERSONAL_MEMORIES_PER_USER = 20
MAX_SHARED_MEMORIES_TOTAL = 40
MAX_MEMORY_CONTENT_CHARS = 300

_DEDUP_STRIP_RE = re.compile(r"[\s\u200b\u200c\u200d\u2060\ufeff。，、！？.,!?;:：；「」『』()（）]+")
_PERSONAL_SCOPE_ALIASES = frozenset({"personal", "me", "my", "private", "self", "個人", "自己", "我", "私人"})
_SHARED_SCOPE_ALIASES = frozenset({"shared", "group", "public", "guild", "common", "群組", "共用", "共同", "大家"})

FEEDBACK_CATEGORIES: tuple[str, ...] = ("wiki", "bug", "feature", "ux", "other")
FEEDBACK_CATEGORY_LABELS: dict[str, str] = {
    "wiki": "📚 Wiki 勘誤/補充",
    "bug": "🐛 功能異常/Bug",
    "feature": "💡 功能建議/許願",
    "ux": "🎨 體驗/排版改善",
    "other": "📝 其他回饋",
}
FEEDBACK_STATUSES: tuple[str, ...] = ("open", "triaged", "resolved", "wontfix")
FEEDBACK_STATUS_LABELS: dict[str, str] = {
    "open": "🟡 待處理",
    "triaged": "🔵 已確認/排程中",
    "resolved": "✅ 已解決",
    "wontfix": "⚪ 暫不處理/關閉",
}
FEEDBACK_CATEGORY_ALIASES: dict[str, str] = {
    "wiki": "wiki",
    "圖鑑": "wiki",
    "黑話": "wiki",
    "資料": "wiki",
    "勘誤": "wiki",
    "知識庫": "wiki",
    "bug": "bug",
    "error": "bug",
    "錯誤": "bug",
    "異常": "bug",
    "故障": "bug",
    "壞掉": "bug",
    "feature": "feature",
    "feat": "feature",
    "suggest": "feature",
    "suggestion": "feature",
    "建議": "feature",
    "許願": "feature",
    "新增": "feature",
    "功能": "feature",
    "ux": "ux",
    "ui": "ux",
    "體驗": "ux",
    "排版": "ux",
    "互動": "ux",
    "語氣": "ux",
    "提示": "ux",
    "other": "other",
    "misc": "other",
    "其他": "other",
}


def get_db_path() -> Path:
    """依環境變數 DB_NAME 動態取得資料庫路徑，預設為 assistant.db (支援不同社群/實例資料隔離)"""
    raw_name = os.getenv("DB_NAME", "assistant.db").strip()
    # 資安防護：僅取檔名部分，防止 Path Traversal 路徑穿越
    safe_name = Path(raw_name).name or "assistant.db"
    return DB_DIR / safe_name


# 透過 ContextVar 傳遞當前觸發的 Discord 訊息上下文 (執行緒與非同步安全)
current_discord_msg: contextvars.ContextVar[Optional[discord.Message]] = contextvars.ContextVar("current_discord_msg", default=None)
# 透過 ContextVar 傳遞當前回合被回覆訊息／近況摘錄（供非即時回饋工具自動附帶現場脈絡）
current_feedback_context: contextvars.ContextVar[str] = contextvars.ContextVar("current_feedback_context", default="")
# 透過 ContextVar 記錄當前回合實際呼叫 submit_user_feedback 的真實回執（防範模型未調用工具卻編造編號）
current_feedback_receipts: contextvars.ContextVar[Optional[list[dict]]] = contextvars.ContextVar(
    "current_feedback_receipts", default=None
)


@contextlib.contextmanager
def get_conn():
    """取得並自動管理交易與關閉的 SQLite 連線 Context Manager（防止 Windows 檔案鎖定與連線洩漏）"""
    if not DB_DIR.exists():
        DB_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(get_db_path(), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """初始化助理資料庫表結構（每個資料庫實例僅執行一次建表與 WAL 設定）"""
    db_key = str(get_db_path())
    with _init_lock:
        if db_key in _initialized_dbs:
            return
        DB_DIR.mkdir(parents=True, exist_ok=True)
        IMPORTS_DIR.mkdir(parents=True, exist_ok=True)
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        with get_conn() as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            cursor = conn.cursor()
            # 1. 長期記憶庫
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_name TEXT,
                    user_id INTEGER DEFAULT 0,
                    guild_id INTEGER NOT NULL DEFAULT 0,
                    scope TEXT NOT NULL DEFAULT 'shared',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT
                )
            """)
            # 既有舊資料庫相容遷移（僅在 init_db 执行一次）
            existing_mem_cols = {
                row["name"] if isinstance(row, sqlite3.Row) else row[1]
                for row in cursor.execute("PRAGMA table_info(memories)").fetchall()
            }
            if "user_id" not in existing_mem_cols:
                cursor.execute("ALTER TABLE memories ADD COLUMN user_id INTEGER DEFAULT 0")
            if "guild_id" not in existing_mem_cols:
                cursor.execute("ALTER TABLE memories ADD COLUMN guild_id INTEGER NOT NULL DEFAULT 0")
            if "scope" not in existing_mem_cols:
                cursor.execute("ALTER TABLE memories ADD COLUMN scope TEXT NOT NULL DEFAULT 'shared'")
            if "updated_at" not in existing_mem_cols:
                cursor.execute("ALTER TABLE memories ADD COLUMN updated_at TEXT")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_memories_scope_user ON memories(scope, user_id)")
            # 1b. 頻道滾動對話摘要（供長對話跨視窗記憶壓縮）
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS channel_summaries (
                    channel_id INTEGER PRIMARY KEY,
                    summary_text TEXT NOT NULL,
                    covered_until_msg_id INTEGER NOT NULL DEFAULT 0,
                    covered_until_iso TEXT NOT NULL DEFAULT '',
                    covered_msg_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
            """)
            # 2. 待辦清單
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS todos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_name TEXT,
                    content TEXT NOT NULL,
                    is_done INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                )
            """)
            # 3. 定時提醒（支援週期提醒擴充欄位）
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    user_name TEXT,
                    remind_at TEXT NOT NULL,
                    content TEXT NOT NULL,
                    is_sent INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    recurrence_rule TEXT DEFAULT '',
                    is_active INTEGER DEFAULT 1
                )
            """)
            cursor.execute("PRAGMA table_info(reminders)")
            rem_cols = {row[1] for row in cursor.fetchall()}
            if "recurrence_rule" not in rem_cols:
                cursor.execute("ALTER TABLE reminders ADD COLUMN recurrence_rule TEXT DEFAULT ''")
            if "is_active" not in rem_cols:
                cursor.execute("ALTER TABLE reminders ADD COLUMN is_active INTEGER DEFAULT 1")
            # 3b. 多頻道靈活綁定與單頻道功能開關
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS channel_configs (
                    channel_id INTEGER PRIMARY KEY,
                    guild_id INTEGER DEFAULT 0,
                    mode TEXT NOT NULL DEFAULT 'general',
                    auto_reply INTEGER NOT NULL DEFAULT 1,
                    enable_wiki INTEGER,
                    enable_memory INTEGER,
                    enable_tools INTEGER,
                    enable_board_games INTEGER,
                    enable_flashcard INTEGER,
                    enable_voice_input INTEGER,
                    style_note TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                )
            """)
            # 3c. LLM 與 Wiki 遙測統計 (!stats)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS llm_telemetry_daily (
                    date_str TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    context_label TEXT NOT NULL DEFAULT 'AI',
                    calls INTEGER NOT NULL DEFAULT 0,
                    successes INTEGER NOT NULL DEFAULT 0,
                    fallbacks INTEGER NOT NULL DEFAULT 0,
                    err_429 INTEGER NOT NULL DEFAULT 0,
                    err_503 INTEGER NOT NULL DEFAULT 0,
                    err_404 INTEGER NOT NULL DEFAULT 0,
                    err_timeout INTEGER NOT NULL DEFAULT 0,
                    err_other INTEGER NOT NULL DEFAULT 0,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    total_latency_ms INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (date_str, model_name, context_label)
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS wiki_miss_telemetry (
                    query_norm TEXT PRIMARY KEY,
                    sample_query TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'auto_rag',
                    miss_count INTEGER NOT NULL DEFAULT 1,
                    last_seen TEXT NOT NULL
                )
            """)
            # 4. 頻道/討論串對話重設時間點 (持久化 !reset)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS channel_states (
                    channel_id INTEGER PRIMARY KEY,
                    reset_at TEXT NOT NULL
                )
            """)
            # 5. 機器人執行期動態設定覆寫 (!setup 面板)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS bot_runtime_config (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            # 6. 非即時使用者回饋與建議信箱（永不注入聊天 System Prompt，避免干擾模型效能）
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS feedback_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'other',
                    summary TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    source TEXT NOT NULL DEFAULT 'command',
                    reporter_id INTEGER DEFAULT 0,
                    reporter_name TEXT DEFAULT '',
                    channel_id INTEGER DEFAULT 0,
                    message_jump_url TEXT DEFAULT '',
                    context_excerpt TEXT DEFAULT '',
                    resolution_note TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS feedback_diagnostics (
                    report_id INTEGER PRIMARY KEY REFERENCES feedback_reports(id) ON DELETE CASCADE,
                    snapshots TEXT NOT NULL
                )
            """)
            # 7. 機器人全功能黑名單（guild_id = 0 代表全服封鎖）
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS bot_blacklist (
                    guild_id INTEGER NOT NULL DEFAULT 0,
                    user_id INTEGER NOT NULL,
                    user_name TEXT DEFAULT '',
                    reason TEXT DEFAULT '',
                    added_by_id INTEGER DEFAULT 0,
                    added_by_name TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (guild_id, user_id)
                )
            """)
            # 8. 各伺服器斜線指令樹同步雜湊（避免每次重啟重複呼叫 Discord Sync API）
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS slash_sync_state (
                    guild_id INTEGER PRIMARY KEY,
                    commands_hash TEXT NOT NULL,
                    synced_at TEXT NOT NULL
                )
            """)
            conn.commit()
        _initialized_dbs.add(db_key)
        with _blacklist_lock:
            _blacklist_cache.pop(db_key, None)
        with _channel_config_lock:
            _channel_config_cache.pop(db_key, None)


# -------------------------------------------------------------
# 領域資料存取模組匯出 (Re-export domain CRUD functions)
# -------------------------------------------------------------
from engines.assistant_storage import (  # noqa: E402, F401
    _normalize_memory_for_dedup,
    _refresh_blacklist_cache,
    _sanitize_feedback_jump_url,
    _sanitize_memory_prompt_text,
    add_bot_blacklist,
    add_feedback_report,
    add_memory,
    add_reminder,
    add_todo,
    advance_or_complete_reminder,
    cancel_reminder,
    clear_channel_reset,
    clear_runtime_config_overrides,
    clear_slash_sync_hash,
    clear_telemetry_stats,
    complete_todo_by_id,
    complete_todo_by_keyword,
    compute_next_recurrence,
    delete_channel_config,
    delete_channel_summary,
    delete_feedback_report,
    delete_memory,
    delete_memory_with_permission,
    delete_todo,
    format_feedback_markdown,
    format_memories_for_prompt,
    format_personal_memories_for_prompt,
    format_shared_memories_for_prompt,
    get_all_memories,
    get_bot_blacklist_entry,
    get_channel_config,
    get_channel_reset,
    get_channel_summary,
    get_feedback_counts,
    get_feedback_report,
    get_llm_telemetry_summary,
    get_memory_by_id,
    get_pending_due_reminders,
    get_runtime_config_overrides,
    get_slash_sync_hash,
    get_wiki_miss_top,
    is_user_blacklisted,
    list_bot_blacklist,
    list_channel_configs,
    list_feedback_reports,
    list_todos,
    list_upcoming_reminders,
    mark_reminder_sent,
    normalize_feedback_category,
    normalize_memory_scope,
    parse_iso_datetime,
    parse_recurrence_spec,
    record_llm_telemetry,
    record_wiki_miss,
    remove_bot_blacklist,
    save_memory,
    set_channel_reset,
    set_runtime_config_override,
    set_slash_sync_hash,
    snooze_reminder,
    split_formatted_memory_blocks,
    stop_recurring_reminder,
    update_feedback_status,
    upsert_channel_config,
    upsert_channel_summary,
)
