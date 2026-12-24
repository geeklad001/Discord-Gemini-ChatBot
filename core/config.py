"""Configuration, profile/env resolution, and shared formatting helpers."""

import contextlib
import contextvars
import logging
import os
import sys
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from dotenv import dotenv_values, load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
APP_VERSION = "2.10.1"

MAX_IMAGE_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 圖片上限 10 MB
MAX_TEXT_ATTACHMENT_BYTES = 2 * 1024 * 1024    # 文字設定檔上限 2 MB
MAX_APKG_ATTACHMENT_BYTES = 25 * 1024 * 1024   # Anki 牌組上限 25 MB
MAX_AUDIO_ATTACHMENT_BYTES = 3 * 1024 * 1024   # 語音附件上限 3 MB
MAX_AUDIO_DURATION_SECONDS = 30                # 語音訊息時長上限 30 秒

DEFAULT_PRIMARY_MODEL = "gemini-flash-lite-latest"
STRICT_FLASH_LITE_FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
]
DEFAULT_FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-flash-latest",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-2.5-flash",
    "gemma-4-26b-a4b-it",
    "gemma-4-31b-it",
]
DEFAULT_FINAL_FALLBACK_MODEL = "gemini-flash-lite-latest"
FLASH_LITE_PRESET_MODELS = (
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-flash-latest",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-2.5-flash",
    "gemma-4-26b-a4b-it",
    "gemma-4-31b-it",
)

_RUNTIME_OVERRIDE_BOOL_KEYS: frozenset[str] = frozenset({
    "enable_japanese_mode",
    "enable_flashcard_mode",
    "enable_game_wiki",
    "wiki_require_approval",
    "enable_board_games",
    "enable_voice_tts",
    "enable_general_voice_input",
    "enable_safety_guardrail",
    "enforce_traditional_chinese",
    "tts_ai_auto_read_jp",
    "tts_ai_auto_read_general",
    "auto_sync_slash_commands",
    "disable_prefix_commands",
})
_RUNTIME_OVERRIDE_SAFE_KEYS: frozenset[str] = _RUNTIME_OVERRIDE_BOOL_KEYS | frozenset({
    "target_channel_id",
    "tts_channel_id",
    "general_channel_id",
    "primary_model",
    "fallback_models",
    "final_fallback_model",
    "openai_base_url",
    "openai_default_model",
    "llm_profiles_file",
})
RUNTIME_CONFIG_ALLOWED_KEYS: frozenset[str] = _RUNTIME_OVERRIDE_SAFE_KEYS

current_bot_settings: contextvars.ContextVar[Optional["BotSettings"]] = contextvars.ContextVar(
    "current_bot_settings", default=None
)
current_bot_client: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "current_bot_client", default=None
)


@contextlib.contextmanager
def use_runtime_settings(settings: Optional["BotSettings"], bot: Any = None):
    """Temporarily bind active BotSettings (and optional Bot client) for the current execution context."""
    tok_settings = current_bot_settings.set(settings)
    tok_bot = current_bot_client.set(bot) if bot is not None else None
    try:
        yield
    finally:
        if tok_bot is not None:
            current_bot_client.reset(tok_bot)
        current_bot_settings.reset(tok_settings)


def get_effective_bool_setting(attr_name: str, env_name: str, default: bool = True) -> bool:
    """Read boolean setting from active ContextVar BotSettings first, falling back to os.getenv."""
    active = current_bot_settings.get()
    if active is not None and hasattr(active, attr_name):
        return bool(getattr(active, attr_name))
    return _parse_bool(os.getenv(env_name), default=default)


def get_effective_channel_id(attr_name: str, env_name: str) -> Optional[int]:
    """Read optional channel ID from active ContextVar BotSettings first, falling back to os.getenv."""
    active = current_bot_settings.get()
    if active is not None and hasattr(active, attr_name):
        val = getattr(active, attr_name)
        if not val:
            return None
        try:
            cid = int(val)
            return cid if cid > 0 else None
        except (TypeError, ValueError):
            return None
    return _parse_optional_channel_id(os.getenv(env_name), env_name, None)


def get_effective_owner_ids() -> tuple[int, ...]:
    """Resolve effective Bot Owner IDs from active BotSettings/bot client, or os.getenv fallback."""
    active = current_bot_settings.get()
    base_ids: list[int] = (
        list(active.bot_owner_ids)
        if active is not None
        else list(_parse_int_tuple(os.getenv("BOT_OWNER_IDS")))
    )
    bot = current_bot_client.get()
    if bot is not None:
        raw_owner_id = getattr(bot, "owner_id", None)
        if isinstance(raw_owner_id, int) and not isinstance(raw_owner_id, bool) and raw_owner_id > 0:
            if raw_owner_id not in base_ids:
                base_ids.append(raw_owner_id)
        raw_owner_ids = getattr(bot, "owner_ids", None)
        if raw_owner_ids:
            for item in raw_owner_ids:
                if isinstance(item, int) and not isinstance(item, bool) and item > 0 and item not in base_ids:
                    base_ids.append(item)
    return tuple(base_ids)


def _strip_inline_comment(raw: Optional[str]) -> str:
    if raw is None:
        return ""
    return raw.split("#", 1)[0].strip()


def _parse_bool(raw: Optional[str], default: bool) -> bool:
    clean = _strip_inline_comment(raw).lower()
    if not clean:
        return default
    if clean in ("true", "1", "yes", "on"):
        return True
    if clean in ("false", "0", "no", "off"):
        return False
    return default


def _parse_int(raw: Optional[str], default: int) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _parse_float(raw: Optional[str], default: float) -> float:
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _parse_int_tuple(raw: Optional[str]) -> tuple[int, ...]:
    if not raw or not raw.strip():
        return ()
    result: list[int] = []
    for token in raw.replace(";", ",").replace(" ", ",").split(","):
        tok = token.strip()
        if not tok:
            continue
        try:
            val = int(tok)
            if val not in result:
                result.append(val)
        except ValueError:
            continue
    return tuple(result)


def _parse_optional_channel_id(raw: Optional[str], env_name: str, logger: Optional[logging.Logger]) -> Optional[int]:
    if not raw or not raw.strip():
        return None
    try:
        return int(raw.strip())
    except ValueError:
        if logger:
            logger.warning(f"⚠️ {env_name} 格式不正確，將略過此頻道設定。")
        return None


def configure_windows_utf8() -> None:
    """Force UTF-8 stdout/stderr on Windows consoles to prevent Emoji encoding errors."""
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream and stream.encoding and stream.encoding.lower() != "utf-8":
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def resolve_env_file(argv: Optional[list[str]] = None) -> str:
    """Resolve target .env filename from BOT_ENV_FILE or CLI flags (--profile / --env)."""
    env_file = os.getenv("BOT_ENV_FILE")
    args = sys.argv[1:] if argv is None else argv
    for arg in args:
        if arg.startswith("--profile="):
            prof = Path(arg.split("=", 1)[1].strip()).name
            if prof:
                env_file = f".env.{prof}"
        elif arg.startswith("--env="):
            candidate = Path(arg.split("=", 1)[1].strip()).name
            if candidate:
                env_file = candidate
    return env_file or ".env"


def init_runtime_env(argv: Optional[list[str]] = None, override: bool = False) -> str:
    """Configure console encoding and load the selected .env file before reading settings."""
    configure_windows_utf8()
    env_file = resolve_env_file(argv)
    env_path = BASE_DIR / env_file
    load_dotenv(dotenv_path=env_path, override=override)
    return env_file


@dataclass
class BotSettings:
    """Runtime settings and feature flags loaded after dotenv initialization."""

    env_file: str
    bot_instance_name: str
    discord_bot_token: str
    gemini_api_key: str
    target_channel_id: int
    tts_channel_id: Optional[int] = None
    general_channel_id: Optional[int] = None
    enable_japanese_mode: bool = True
    enable_flashcard_mode: bool = True
    enable_game_wiki: bool = True
    wiki_require_approval: bool = True
    game_wiki_dir: str = ""
    enable_board_games: bool = True
    enable_voice_tts: bool = True
    enable_general_voice_input: bool = False
    enable_safety_guardrail: bool = True
    enforce_traditional_chinese: bool = True
    disable_safety_settings: bool = True
    enable_local_video: bool = True
    local_video_context_tokens: int = 8192
    enable_user_voice_clone: bool = False
    auto_sync_slash_commands: bool = True
    disable_prefix_commands: bool = True
    primary_model: str = DEFAULT_PRIMARY_MODEL
    fallback_models: list[str] = field(default_factory=lambda: list(DEFAULT_FALLBACK_MODELS))
    final_fallback_model: str = DEFAULT_FINAL_FALLBACK_MODEL
    openai_base_url: str = ""
    openai_api_key: str = ""
    openai_default_model: str = ""
    llm_profiles_file: str = "data/llm_profiles.json"
    sliding_window_limit: int = 50
    thread_window_limit: int = 100
    enable_rolling_summary: bool = True
    rolling_summary_recent_limit: int = 35
    rolling_summary_trigger_messages: int = 20
    reply_chain_max_depth: int = 3
    system_prompt_file: str = "system_prompt.txt"
    general_prompt_file: str = "general_prompt.txt"
    tts_api_url: str = "http://127.0.0.1:9880"
    tts_api_token: str = ""
    tts_default_voice: str = "edge:zh-TW-HsiaoChenNeural"
    tts_jp_voice: str = "edge:ja-JP-NanamiNeural"
    tts_volume_boost: float = 1.25
    tts_max_chars: int = 500
    tts_f5_max_chars: int = 200
    tts_f5_taiwan_readings: bool = True
    tts_ai_auto_read_jp: bool = True
    tts_ai_auto_read_general: bool = False
    tts_clone_max_per_user: int = 2
    tts_clone_max_total: int = 40
    tts_clone_cooldown_seconds: int = 600
    tts_clone_approval_mode: str = "auto"
    bot_owner_ids: tuple[int, ...] = ()
    extra_general_channel_ids: tuple[int, ...] = ()
    chat_debounce_seconds: float = 1.2

    @property
    def models_to_try(self) -> list[str]:
        return [self.primary_model] + [m for m in self.fallback_models if m != self.primary_model]


def reload_settings_snapshot(env_file: str, logger: Optional[logging.Logger] = None) -> BotSettings:
    """Parse and validate without mutating the running process or its SQLite identity."""
    values = dict(os.environ)
    values.update({k: v for k, v in dotenv_values(BASE_DIR / env_file).items() if v is not None})
    return load_settings(env_file, logger, environ=values)


def load_settings(env_file: str = ".env", logger: Optional[logging.Logger] = None, *, environ=None) -> BotSettings:
    """Build BotSettings from environment variables and validate required keys."""
    getenv = (os.environ if environ is None else environ).get
    discord_token = (getenv("DISCORD_BOT_TOKEN") or "").strip()
    gemini_key = (getenv("GEMINI_API_KEY") or "").strip()
    openai_base_url = (getenv("OPENAI_BASE_URL") or "").strip().rstrip("/")
    openai_api_key = (getenv("OPENAI_API_KEY") or "").strip()
    openai_default_model = (getenv("OPENAI_MODEL") or getenv("OPENAI_DEFAULT_MODEL") or "").strip()
    llm_profiles_file = (getenv("LLM_PROFILES_FILE") or "data/llm_profiles.json").strip() or "data/llm_profiles.json"
    target_raw = (getenv("TARGET_CHANNEL_ID") or "").strip()

    has_gemini = bool(gemini_key)
    has_openai = bool(openai_base_url and openai_default_model)
    if not discord_token or not target_raw or (not has_gemini and not has_openai):
        raise ValueError(
            "缺少環境變數！請確認 .env 檔案中是否已設定 DISCORD_BOT_TOKEN、TARGET_CHANNEL_ID，"
            "以及 GEMINI_API_KEY（或 OPENAI_BASE_URL ＋ OPENAI_MODEL）。"
        )

    if openai_base_url:
        parsed_url = urllib.parse.urlparse(openai_base_url)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.hostname:
            raise ValueError("OPENAI_BASE_URL 格式不正確，僅支援有效的 http:// 或 https:// 網址。")

    try:
        target_channel_id = int(target_raw)
    except ValueError as exc:
        raise ValueError("TARGET_CHANNEL_ID 必須為純數字！請檢查 .env 設定。") from exc

    fb_raw = getenv("FALLBACK_MODELS", "").strip()
    if fb_raw:
        fallback_models = [m.strip() for m in fb_raw.split(",") if m.strip()]
    elif not has_gemini and has_openai:
        fallback_models = []
    else:
        fallback_models = list(DEFAULT_FALLBACK_MODELS)

    primary_raw = (getenv("PRIMARY_MODEL") or "").strip()
    if primary_raw:
        primary_model = primary_raw
    elif not has_gemini and has_openai:
        primary_model = "openai-default"
    else:
        primary_model = DEFAULT_PRIMARY_MODEL

    final_fb_raw = _strip_inline_comment(getenv("FINAL_FALLBACK_MODEL"))
    if final_fb_raw.lower() in ("none", "off", "false", "disable"):
        final_fallback_model = ""
    elif final_fb_raw:
        final_fallback_model = final_fb_raw
    elif not has_gemini and has_openai:
        final_fallback_model = ""
    else:
        final_fallback_model = primary_model if "flash-lite" in primary_model.lower() else DEFAULT_FINAL_FALLBACK_MODEL
    tts_api_raw = getenv("TTS_API_URL")
    tts_api_url = "http://127.0.0.1:9880" if tts_api_raw is None else tts_api_raw.strip()
    raw_clone_mode = (getenv("TTS_CLONE_APPROVAL_MODE", "auto") or "auto").strip().lower()
    clone_approval_mode = raw_clone_mode if raw_clone_mode in ("auto", "manual") else "auto"

    return BotSettings(
        env_file=env_file,
        bot_instance_name=(getenv("BOT_INSTANCE_NAME", "DiscordGeminiBot") or "DiscordGeminiBot").strip(),
        discord_bot_token=discord_token,
        gemini_api_key=gemini_key,
        target_channel_id=target_channel_id,
        tts_channel_id=_parse_optional_channel_id(getenv("TTS_CHANNEL_ID"), "TTS_CHANNEL_ID", logger),
        general_channel_id=_parse_optional_channel_id(getenv("GENERAL_CHANNEL_ID"), "GENERAL_CHANNEL_ID", logger),
        enable_japanese_mode=_parse_bool(getenv("ENABLE_JAPANESE_MODE"), default=True),
        enable_flashcard_mode=_parse_bool(getenv("ENABLE_FLASHCARD_MODE"), default=True),
        enable_game_wiki=_parse_bool(getenv("ENABLE_GAME_WIKI"), default=True),
        wiki_require_approval=_parse_bool(getenv("WIKI_REQUIRE_APPROVAL"), default=True),
        game_wiki_dir=(getenv("GAME_WIKI_DIR") or "").strip(),
        enable_board_games=_parse_bool(getenv("ENABLE_BOARD_GAMES"), default=True),
        enable_voice_tts=_parse_bool(getenv("ENABLE_VOICE_TTS"), default=True),
        enable_general_voice_input=_parse_bool(getenv("ENABLE_GENERAL_VOICE_INPUT"), default=False),
        enable_safety_guardrail=_parse_bool(getenv("ENABLE_SAFETY_GUARDRAIL"), default=True),
        enforce_traditional_chinese=_parse_bool(getenv("ENFORCE_TRADITIONAL_CHINESE"), default=True),
        disable_safety_settings=_parse_bool(getenv("DISABLE_SAFETY_SETTINGS"), default=True),
        enable_user_voice_clone=_parse_bool(
            getenv("ENABLE_USER_VOICE_CLONE")
            or getenv("ALLOW_USER_VOICE_CLONE")
            or getenv("ALLOW_VOICE_CLONE")
            or getenv("ENABLE_VOICE_CLONE"),
            default=False,
        ),
        enable_local_video=_parse_bool(getenv("ENABLE_LOCAL_VIDEO"), default=True),
        local_video_context_tokens=max(4096, _parse_int(getenv("LOCAL_VIDEO_CONTEXT_TOKENS"), default=8192)),
        auto_sync_slash_commands=_parse_bool(getenv("AUTO_SYNC_SLASH_COMMANDS"), default=True),
        disable_prefix_commands=_parse_bool(getenv("DISABLE_PREFIX_COMMANDS"), default=True),
        primary_model=primary_model,
        fallback_models=fallback_models,
        final_fallback_model=final_fallback_model,
        openai_base_url=openai_base_url,
        openai_api_key=openai_api_key,
        openai_default_model=openai_default_model,
        llm_profiles_file=llm_profiles_file,
        sliding_window_limit=max(10, min(120, _parse_int(getenv("SLIDING_WINDOW_LIMIT"), default=50))),
        thread_window_limit=max(20, min(200, _parse_int(getenv("THREAD_WINDOW_LIMIT"), default=100))),
        enable_rolling_summary=_parse_bool(getenv("ENABLE_ROLLING_SUMMARY"), default=True),
        rolling_summary_recent_limit=max(15, min(80, _parse_int(getenv("ROLLING_SUMMARY_RECENT_LIMIT"), default=35))),
        rolling_summary_trigger_messages=max(10, min(60, _parse_int(getenv("ROLLING_SUMMARY_TRIGGER_MESSAGES"), default=20))),
        reply_chain_max_depth=max(0, min(5, _parse_int(getenv("REPLY_CHAIN_MAX_DEPTH"), default=3))),
        system_prompt_file=(getenv("SYSTEM_PROMPT_FILE", "system_prompt.txt") or "system_prompt.txt").strip(),
        general_prompt_file=(getenv("GENERAL_PROMPT_FILE", "general_prompt.txt") or "general_prompt.txt").strip(),
        tts_api_url=tts_api_url,
        tts_api_token=(getenv("TTS_API_TOKEN") or "").strip(),
        tts_default_voice=(getenv("TTS_DEFAULT_VOICE", "edge:zh-TW-HsiaoChenNeural") or "edge:zh-TW-HsiaoChenNeural").strip(),
        tts_jp_voice=(getenv("TTS_JP_VOICE", "edge:ja-JP-NanamiNeural") or "edge:ja-JP-NanamiNeural").strip(),
        tts_volume_boost=max(0.2, min(3.0, _parse_float(getenv("TTS_VOLUME_BOOST"), default=1.25))),
        tts_max_chars=max(30, min(2000, _parse_int(getenv("TTS_MAX_CHARS"), default=500))),
        tts_f5_max_chars=max(20, min(1000, _parse_int(getenv("TTS_F5_MAX_CHARS"), default=200))),
        tts_f5_taiwan_readings=_parse_bool(getenv("TTS_F5_TAIWAN_READINGS"), default=True),
        tts_ai_auto_read_jp=_parse_bool(getenv("TTS_AI_AUTO_READ_JP"), default=True),
        tts_ai_auto_read_general=_parse_bool(getenv("TTS_AI_AUTO_READ_GENERAL"), default=False),
        tts_clone_max_per_user=max(1, min(5, _parse_int(getenv("TTS_CLONE_MAX_PER_USER"), default=2))),
        tts_clone_max_total=max(1, min(200, _parse_int(getenv("TTS_CLONE_MAX_TOTAL"), default=40))),
        tts_clone_cooldown_seconds=max(0, min(86400, _parse_int(getenv("TTS_CLONE_COOLDOWN_SECONDS"), default=600))),
        tts_clone_approval_mode=clone_approval_mode,
        bot_owner_ids=_parse_int_tuple(getenv("BOT_OWNER_IDS")),
        extra_general_channel_ids=_parse_int_tuple(getenv("EXTRA_GENERAL_CHANNEL_IDS")),
        chat_debounce_seconds=max(0.0, min(5.0, _parse_float(getenv("CHAT_DEBOUNCE_SECONDS"), default=1.2))),
    )


def apply_runtime_overrides(settings: BotSettings, overrides: dict[str, str]) -> list[str]:
    """Apply safe, non-secret runtime overrides onto BotSettings and return applied keys."""
    if not overrides:
        return []

    applied: list[str] = []
    for key, raw_val in overrides.items():
        if key not in _RUNTIME_OVERRIDE_SAFE_KEYS:
            continue

        raw_str = "" if raw_val is None else str(raw_val)

        if key in _RUNTIME_OVERRIDE_BOOL_KEYS:
            clean = _strip_inline_comment(raw_str).lower()
            if clean in ("true", "1", "yes", "on", "false", "0", "no", "off"):
                current = bool(getattr(settings, key))
                setattr(settings, key, _parse_bool(raw_str, current))
                applied.append(key)
            continue

        if key == "target_channel_id":
            try:
                parsed_id = int(raw_str.strip())
            except ValueError:
                parsed_id = 0
            if parsed_id > 0:
                settings.target_channel_id = parsed_id
                applied.append(key)
            continue

        if key in ("tts_channel_id", "general_channel_id"):
            stripped = raw_str.strip()
            if stripped == "":
                setattr(settings, key, None)
                applied.append(key)
            else:
                parsed_id = _parse_optional_channel_id(stripped, key.upper(), None)
                if parsed_id is not None and parsed_id > 0:
                    setattr(settings, key, parsed_id)
                    applied.append(key)
            continue

        if key == "primary_model":
            stripped = _strip_inline_comment(raw_str)
            if stripped:
                settings.primary_model = stripped
                applied.append(key)
            continue

        if key == "final_fallback_model":
            stripped = _strip_inline_comment(raw_str)
            if stripped.lower() in ("none", "off", "false", "disable"):
                settings.final_fallback_model = ""
                applied.append(key)
            elif stripped:
                settings.final_fallback_model = stripped
                applied.append(key)
            continue

        if key == "fallback_models":
            models = [m.strip() for m in raw_str.split(",") if m.strip()]
            if models:
                settings.fallback_models = models
                applied.append(key)
            continue

        if key == "openai_base_url":
            stripped = _strip_inline_comment(raw_str).rstrip("/")
            if not stripped:
                settings.openai_base_url = ""
                applied.append(key)
            else:
                parsed_url = urllib.parse.urlparse(stripped)
                if parsed_url.scheme in ("http", "https") and parsed_url.hostname:
                    settings.openai_base_url = stripped
                    applied.append(key)
            continue

        if key == "openai_default_model":
            settings.openai_default_model = _strip_inline_comment(raw_str)
            applied.append(key)
            continue

        if key == "llm_profiles_file":
            stripped = _strip_inline_comment(raw_str)
            if stripped:
                settings.llm_profiles_file = stripped
                applied.append(key)
            continue

    return applied


def truncate_embed_text(text: str, max_len: int = 3800) -> str:
    """Prevent exceeding Discord Embed Description (4096) or Field (1024) limits."""
    if len(text) <= max_len:
        return text
    return text[:max_len] + "\n\n*...（內容過長已自動截斷顯示）*"


def resolve_prompt_path(prompt_filename: str) -> Path:
    """Resolve prompt file under prompts/ (preferred) or legacy root path (e.g., *_personal.txt)."""
    clean_name = Path((prompt_filename or "").strip()).name
    if not clean_name:
        return BASE_DIR / "prompts" / "general_prompt.txt"
    prompts_candidate = BASE_DIR / "prompts" / clean_name
    if prompts_candidate.is_file():
        return prompts_candidate
    legacy_candidate = BASE_DIR / clean_name
    if legacy_candidate.is_file():
        return legacy_candidate
    return prompts_candidate


def is_configured_owner(settings: BotSettings, user_id: Optional[int]) -> bool:
    """Return True if user_id is explicitly listed in BOT_OWNER_IDS."""
    if user_id is None:
        return False
    try:
        return int(user_id) in settings.bot_owner_ids
    except (TypeError, ValueError):
        return False


async def is_bot_owner(bot: Any, settings: BotSettings, user: Any) -> bool:
    """Check cross-server Bot Owner authority via BOT_OWNER_IDS or Discord application owner."""
    if user is None:
        return False
    if is_configured_owner(settings, getattr(user, "id", None)):
        return True
    try:
        owner_fn = getattr(bot, "is_owner", None)
        if callable(owner_fn):
            return bool(await owner_fn(user))
    except Exception:
        return False
    return False


def resolve_bot_display_name(
    bot: Any = None,
    *,
    guild: Any = None,
    channel: Any = None,
    settings: Optional[BotSettings] = None,
    fallback: str = "機器人",
    max_len: int = 24,
) -> str:
    """Resolve the bot's display name in a guild (server nickname > global display name > instance name > fallback)."""
    resolved_guild = guild if guild is not None else getattr(channel, "guild", None)
    candidates: list[Any] = []
    if resolved_guild is not None:
        me = getattr(resolved_guild, "me", None)
        if me is not None:
            candidates.append(getattr(me, "display_name", None))
            candidates.append(getattr(me, "nick", None))
            candidates.append(getattr(me, "name", None))
    if bot is not None:
        user = getattr(bot, "user", None)
        if user is not None:
            candidates.append(getattr(user, "display_name", None))
            candidates.append(getattr(user, "name", None))
    if settings is not None:
        candidates.append(getattr(settings, "bot_instance_name", None))
    candidates.append(fallback)

    for raw in candidates:
        if isinstance(raw, str):
            clean = " ".join(raw.split()).strip()
            if clean:
                return clean[:max_len] if max_len > 0 else clean
    return fallback
