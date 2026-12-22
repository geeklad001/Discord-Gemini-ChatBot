"""Per-model parameter profiles, multi-backend resolution, SQLite/JSON persistence, and secret redaction."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import urllib.parse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from core.config import BASE_DIR, BotSettings, current_bot_settings

logger = logging.getLogger("DiscordGeminiBot.llm_profiles")

VALID_BACKENDS = frozenset({"gemini", "openai_compat"})
VALID_SYSTEM_ROLES = frozenset({"system", "developer", "user"})
VALID_REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high"})

_PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_ENV_VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_FORBIDDEN_SECRET_KEYS = frozenset({"api_key", "raw_api_key", "secret", "token", "gemini_api_key", "openai_api_key"})

_active_settings_lock = threading.Lock()
_active_settings: Optional[BotSettings] = None

_profile_init_lock = threading.Lock()
_initialized_profile_dbs: set[str] = set()


@dataclass
class ModelProfile:
    """Configuration & capability profile for a Gemini or OpenAI-compatible model."""

    profile_id: str
    label: str
    backend: str  # "gemini" | "openai_compat"
    model: str
    base_url: str = ""
    api_key_env: str = ""
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    presence_penalty: Optional[float] = None
    frequency_penalty: Optional[float] = None
    reasoning_effort: Optional[str] = None
    timeout: Optional[float] = None
    system_role: str = "system"
    strip_think_tags: bool = True
    extra_body: dict[str, Any] = field(default_factory=dict)
    supports_vision: bool = True
    supports_tools: bool = True
    supports_audio: bool = False
    supports_video: bool = False
    supports_json_mode: bool = True


def set_active_settings(settings: Optional[BotSettings]) -> None:
    """Store fallback active BotSettings for callers that do not pass `settings` explicitly."""
    global _active_settings
    with _active_settings_lock:
        _active_settings = settings


def get_active_settings() -> Optional[BotSettings]:
    """Return active BotSettings from ContextVar first, falling back to module-level active settings."""
    ctx_settings = current_bot_settings.get()
    if ctx_settings is not None:
        return ctx_settings
    with _active_settings_lock:
        return _active_settings


def validate_profile_id(profile_id: str) -> str:
    """Validate and return a safe profile_id."""
    clean = (profile_id or "").strip()
    if not clean or not _PROFILE_ID_RE.match(clean):
        raise ValueError(
            "profile_id 格式無效（僅允許 1~64 字元英數字與 . _ : -，且不可含空白或斜線）。"
        )
    return clean


def validate_base_url(url: str) -> str:
    """Validate an HTTP(S) base URL (local and LAN IPs allowed) and strip trailing slash."""
    clean = (url or "").strip().rstrip("/")
    if not clean:
        return ""
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"base_url 格式無效，僅支援有效的 http:// 或 https:// 網址：{clean!r}")
    return clean


def _clamp_float(val: Any, lo: float, hi: float, name: str) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        num = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必須為數字。") from exc
    return max(lo, min(hi, num))


def _clamp_int(val: Any, lo: int, hi: int, name: str) -> Optional[int]:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        raise ValueError(f"{name} 必須為整數。")
    try:
        num = int(float(val)) if isinstance(val, str) and "." in val else int(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必須為整數。") from exc
    return max(lo, min(hi, num))


def _parse_bool_val(val: Any, default: bool) -> bool:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in ("true", "1", "yes", "on"):
        return True
    if s in ("false", "0", "no", "off"):
        return False
    return default


def _parse_extra_body(raw: Any) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return {}
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"extra_body JSON 解析失敗：{exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("extra_body 必須為 JSON 物件（dict）。")
        return dict(parsed)
    if isinstance(raw, dict):
        return dict(raw)
    raise ValueError("extra_body 必須為字典或 JSON 物件字串。")


def validate_and_normalize_profile_dict(
    data: dict[str, Any],
    *,
    profile_id_override: Optional[str] = None,
) -> ModelProfile:
    """Validate raw profile mapping (rejecting raw secrets) and clamp numeric parameters."""
    if not isinstance(data, dict):
        raise ValueError("模型設定檔項目必須為字典物件。")

    for key in data.keys():
        low_key = str(key).strip().lower()
        if low_key in _FORBIDDEN_SECRET_KEYS:
            raise ValueError(
                f"禁止在設定檔或資料庫中直接儲存明文金鑰欄位 `{key}`，請改用 `api_key_env` 指定環境變數名稱。"
            )

    pid = validate_profile_id(str(profile_id_override or data.get("profile_id") or ""))
    backend = str(data.get("backend") or "openai_compat").strip().lower()
    if backend not in VALID_BACKENDS:
        raise ValueError(f"不支援的 backend：{backend!r}（僅支援 gemini / openai_compat）。")

    model = str(data.get("model") or "").strip()
    if not model:
        raise ValueError(f"設定檔 `{pid}` 缺少必填的 `model` 名稱。")

    label = str(data.get("label") or model).strip() or model
    base_url = validate_base_url(str(data.get("base_url") or ""))

    api_key_env = str(data.get("api_key_env") or "").strip()
    if api_key_env and not _ENV_VAR_NAME_RE.match(api_key_env):
        raise ValueError(
            f"api_key_env `{api_key_env}` 格式無效：必須為環境變數名稱（例如 OPENAI_API_KEY），不可直接填入 API Key。"
        )

    system_role = str(data.get("system_role") or "system").strip().lower()
    if system_role not in VALID_SYSTEM_ROLES:
        raise ValueError(f"system_role `{system_role}` 無效，僅支援 system / developer / user。")

    reasoning_raw = data.get("reasoning_effort")
    reasoning_effort: Optional[str] = None
    if reasoning_raw is not None and str(reasoning_raw).strip() != "":
        re_clean = str(reasoning_raw).strip().lower()
        if re_clean not in VALID_REASONING_EFFORTS:
            raise ValueError(
                f"reasoning_effort `{re_clean}` 無效，僅支援 none / minimal / low / medium / high。"
            )
        reasoning_effort = re_clean

    extra_raw = data.get("extra_body")
    if extra_raw is None and "extra_body_json" in data:
        extra_raw = data.get("extra_body_json")
    extra_body = _parse_extra_body(extra_raw)

    is_gemini_native = backend == "gemini" and not str(model).lower().startswith("gemma")
    default_audio = is_gemini_native
    default_video = is_gemini_native

    return ModelProfile(
        profile_id=pid,
        label=label[:100],
        backend=backend,
        model=model,
        base_url=base_url,
        api_key_env=api_key_env,
        temperature=_clamp_float(data.get("temperature"), 0.0, 2.0, "temperature"),
        top_p=_clamp_float(data.get("top_p"), 0.0, 1.0, "top_p"),
        max_tokens=_clamp_int(data.get("max_tokens"), 1, 200000, "max_tokens"),
        presence_penalty=_clamp_float(data.get("presence_penalty"), -2.0, 2.0, "presence_penalty"),
        frequency_penalty=_clamp_float(data.get("frequency_penalty"), -2.0, 2.0, "frequency_penalty"),
        reasoning_effort=reasoning_effort,
        timeout=_clamp_float(data.get("timeout"), 1.0, 600.0, "timeout"),
        system_role=system_role,
        strip_think_tags=_parse_bool_val(data.get("strip_think_tags"), True),
        extra_body=extra_body,
        supports_vision=_parse_bool_val(data.get("supports_vision"), True),
        supports_tools=_parse_bool_val(data.get("supports_tools"), True),
        supports_audio=_parse_bool_val(data.get("supports_audio"), default_audio),
        supports_video=_parse_bool_val(data.get("supports_video"), default_video),
        supports_json_mode=_parse_bool_val(data.get("supports_json_mode"), True),
    )


def _normalize_profile_obj(profile: ModelProfile | dict[str, Any]) -> ModelProfile:
    if isinstance(profile, ModelProfile):
        return validate_and_normalize_profile_dict(asdict(profile))
    if isinstance(profile, dict):
        return validate_and_normalize_profile_dict(profile)
    raise ValueError("profile 必須為 ModelProfile 或 dict。")


def _get_assistant_db():
    import engines.assistant_db as assistant_db

    return assistant_db


def init_llm_profile_tables() -> None:
    """Initialize llm_model_profiles SQLite table (cached once per resolved DB path)."""
    assistant_db = _get_assistant_db()
    db_key = str(assistant_db.get_db_path())
    with _profile_init_lock:
        if db_key in _initialized_profile_dbs:
            return
        with assistant_db.get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS llm_model_profiles (
                    profile_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL DEFAULT '',
                    backend TEXT NOT NULL DEFAULT 'openai_compat',
                    model TEXT NOT NULL,
                    base_url TEXT NOT NULL DEFAULT '',
                    api_key_env TEXT NOT NULL DEFAULT '',
                    temperature REAL,
                    top_p REAL,
                    max_tokens INTEGER,
                    presence_penalty REAL,
                    frequency_penalty REAL,
                    reasoning_effort TEXT,
                    timeout REAL,
                    system_role TEXT NOT NULL DEFAULT 'system',
                    strip_think_tags INTEGER NOT NULL DEFAULT 1,
                    extra_body_json TEXT NOT NULL DEFAULT '{}',
                    supports_vision INTEGER NOT NULL DEFAULT 1,
                    supports_tools INTEGER NOT NULL DEFAULT 1,
                    supports_audio INTEGER NOT NULL DEFAULT 0,
                    supports_video INTEGER NOT NULL DEFAULT 0,
                    supports_json_mode INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        _initialized_profile_dbs.add(db_key)


def _row_to_profile(row: Any) -> ModelProfile:
    data = dict(row)
    return validate_and_normalize_profile_dict(data)


def list_db_profiles() -> dict[str, ModelProfile]:
    """Return all ModelProfiles persisted in SQLite keyed by profile_id."""
    init_llm_profile_tables()
    assistant_db = _get_assistant_db()
    with assistant_db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM llm_model_profiles ORDER BY profile_id ASC"
        ).fetchall()
    result: dict[str, ModelProfile] = {}
    for row in rows:
        try:
            prof = _row_to_profile(row)
            result[prof.profile_id] = prof
        except ValueError as exc:
            logger.warning(f"⚠️ 略過無效資料庫模型設定檔: {exc}")
    return result


def get_db_profile(profile_id: str) -> Optional[ModelProfile]:
    """Fetch a single ModelProfile from SQLite by profile_id."""
    clean_id = (profile_id or "").strip()
    if not clean_id:
        return None
    init_llm_profile_tables()
    assistant_db = _get_assistant_db()
    with assistant_db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM llm_model_profiles WHERE profile_id = ?",
            (clean_id,),
        ).fetchone()
    if not row:
        return None
    return _row_to_profile(row)


def upsert_db_profile(profile: ModelProfile | dict[str, Any]) -> ModelProfile:
    """Validate and insert or update a ModelProfile in SQLite."""
    prof = _normalize_profile_obj(profile)
    init_llm_profile_tables()
    assistant_db = _get_assistant_db()
    now_iso = datetime.now(timezone.utc).isoformat()
    extra_json = json.dumps(prof.extra_body or {}, ensure_ascii=False)
    with assistant_db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO llm_model_profiles (
                profile_id, label, backend, model, base_url, api_key_env,
                temperature, top_p, max_tokens, presence_penalty, frequency_penalty,
                reasoning_effort, timeout, system_role, strip_think_tags,
                extra_body_json, supports_vision, supports_tools,
                supports_audio, supports_video, supports_json_mode, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile_id) DO UPDATE SET
                label = excluded.label,
                backend = excluded.backend,
                model = excluded.model,
                base_url = excluded.base_url,
                api_key_env = excluded.api_key_env,
                temperature = excluded.temperature,
                top_p = excluded.top_p,
                max_tokens = excluded.max_tokens,
                presence_penalty = excluded.presence_penalty,
                frequency_penalty = excluded.frequency_penalty,
                reasoning_effort = excluded.reasoning_effort,
                timeout = excluded.timeout,
                system_role = excluded.system_role,
                strip_think_tags = excluded.strip_think_tags,
                extra_body_json = excluded.extra_body_json,
                supports_vision = excluded.supports_vision,
                supports_tools = excluded.supports_tools,
                supports_audio = excluded.supports_audio,
                supports_video = excluded.supports_video,
                supports_json_mode = excluded.supports_json_mode,
                updated_at = excluded.updated_at
            """,
            (
                prof.profile_id,
                prof.label,
                prof.backend,
                prof.model,
                prof.base_url,
                prof.api_key_env,
                prof.temperature,
                prof.top_p,
                prof.max_tokens,
                prof.presence_penalty,
                prof.frequency_penalty,
                prof.reasoning_effort,
                prof.timeout,
                prof.system_role,
                1 if prof.strip_think_tags else 0,
                extra_json,
                1 if prof.supports_vision else 0,
                1 if prof.supports_tools else 0,
                1 if prof.supports_audio else 0,
                1 if prof.supports_video else 0,
                1 if prof.supports_json_mode else 0,
                now_iso,
            ),
        )
        conn.commit()
    return prof


def delete_db_profile(profile_id: str) -> bool:
    """Delete a ModelProfile from SQLite by profile_id."""
    clean_id = (profile_id or "").strip()
    if not clean_id:
        return False
    init_llm_profile_tables()
    assistant_db = _get_assistant_db()
    with assistant_db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM llm_model_profiles WHERE profile_id = ?",
            (clean_id,),
        )
        conn.commit()
        return cur.rowcount > 0


def _resolve_profiles_json_path(settings: Optional[BotSettings] = None) -> Path:
    eff = settings or get_active_settings()
    raw = (getattr(eff, "llm_profiles_file", "") if eff is not None else "") or os.getenv("LLM_PROFILES_FILE", "")
    clean = (raw or "data/llm_profiles.json").strip()
    p = Path(clean)
    return p if p.is_absolute() else (BASE_DIR / p)


def load_profiles_from_json(path: Path, *, strict: bool = False) -> dict[str, ModelProfile]:
    """Load ModelProfiles from a JSON file (`{"profiles": {...}}` or `{id: {...}}`)."""
    if not path.is_file():
        return {}
    try:
        raw_obj = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        if strict:
            raise ValueError(f"無法讀取模型設定檔 {path}: {exc}") from exc
        logger.warning(f"⚠️ 無法解析模型設定檔 {path.name}: {exc}")
        return {}

    if isinstance(raw_obj, dict) and "profiles" in raw_obj:
        container = raw_obj["profiles"]
    else:
        container = raw_obj

    result: dict[str, ModelProfile] = {}
    if isinstance(container, dict):
        items = list(container.items())
    elif isinstance(container, list):
        items = [
            (str(entry.get("profile_id") or ""), entry)
            for entry in container
            if isinstance(entry, dict)
        ]
    else:
        if strict:
            raise ValueError("模型設定檔 JSON 根結構必須為物件或陣列。")
        return {}

    for pid, entry in items:
        try:
            prof = validate_and_normalize_profile_dict(entry, profile_id_override=str(pid))
            result[prof.profile_id] = prof
        except ValueError as exc:
            if strict:
                raise
            logger.warning(f"⚠️ 略過模型設定檔 `{pid}`：{exc}")
    return result


def _inherit_default_base_url(prof: ModelProfile, default_base_url: str) -> ModelProfile:
    if prof.backend == "openai_compat" and not prof.base_url and default_base_url:
        prof.base_url = default_base_url
    return prof


def load_all_profiles(settings: Optional[BotSettings] = None) -> dict[str, ModelProfile]:
    """Merge env default ('openai-default'), optional JSON file profiles, and SQLite profiles."""
    eff = settings or get_active_settings()
    merged: dict[str, ModelProfile] = {}

    default_base_url = validate_base_url(getattr(eff, "openai_base_url", "") if eff is not None else (os.getenv("OPENAI_BASE_URL") or ""))
    default_openai_model = (
        getattr(eff, "openai_default_model", "") if eff is not None else (os.getenv("OPENAI_MODEL") or os.getenv("OPENAI_DEFAULT_MODEL") or "")
    ).strip()

    if default_base_url and default_openai_model:
        merged["openai-default"] = ModelProfile(
            profile_id="openai-default",
            label=f"OpenAI Default ({default_openai_model})"[:100],
            backend="openai_compat",
            model=default_openai_model,
            base_url=default_base_url,
            api_key_env="OPENAI_API_KEY",
            supports_vision=True,
            supports_tools=True,
            supports_audio=False,
            supports_video=False,
            supports_json_mode=True,
        )

    json_path = _resolve_profiles_json_path(eff)
    for pid, prof in load_profiles_from_json(json_path, strict=False).items():
        merged[pid] = _inherit_default_base_url(prof, default_base_url)

    try:
        db_profiles = list_db_profiles()
    except Exception as exc:
        logger.debug(f"讀取 SQLite 模型設定檔略過: {exc}")
        db_profiles = {}

    for pid, prof in db_profiles.items():
        merged[pid] = _inherit_default_base_url(prof, default_base_url)

    return merged


def resolve_model_profile(model_ref: str, settings: Optional[BotSettings] = None, *, profiles: Optional[dict[str, ModelProfile]] = None) -> ModelProfile:
    """Resolve a model reference into a concrete ModelProfile (profile_id > openai:<model> > Gemini default)."""
    ref = (model_ref or "").strip()
    eff = settings or get_active_settings()
    if profiles is None:
        profiles = load_all_profiles(eff)
    if ref in profiles:
        return profiles[ref]

    if ref.lower().startswith("openai:"):
        actual_model = ref.split(":", 1)[1].strip()
        default_base_url = validate_base_url(
            getattr(eff, "openai_base_url", "") if eff is not None else (os.getenv("OPENAI_BASE_URL") or "")
        )
        return ModelProfile(
            profile_id=ref,
            label=actual_model[:100] or ref,
            backend="openai_compat",
            model=actual_model,
            base_url=default_base_url,
            api_key_env="OPENAI_API_KEY",
            supports_vision=True,
            supports_tools=True,
            supports_audio=False,
            supports_video=False,
            supports_json_mode=True,
        )

    is_gemma = ref.lower().startswith("gemma")
    return ModelProfile(
        profile_id=ref,
        label=ref[:100],
        backend="gemini",
        model=ref,
        supports_vision=True,
        supports_tools=True,
        supports_audio=not is_gemma,
        supports_video=not is_gemma,
        supports_json_mode=True,
    )


def resolve_profile_api_key(profile: ModelProfile, settings: Optional[BotSettings] = None) -> str:
    """Resolve the API key for a ModelProfile dynamically from env or active BotSettings."""
    eff = settings or get_active_settings()
    env_name = (profile.api_key_env or "").strip()
    if env_name:
        env_val = (os.getenv(env_name) or "").strip()
        if env_val:
            return env_val
        if env_name == "OPENAI_API_KEY" and eff is not None and eff.openai_api_key:
            return eff.openai_api_key.strip()
        if env_name == "GEMINI_API_KEY" and eff is not None and eff.gemini_api_key:
            return eff.gemini_api_key.strip()
        return ""

    if profile.backend == "openai_compat":
        if eff is not None and eff.openai_api_key:
            return eff.openai_api_key.strip()
        return (os.getenv("OPENAI_API_KEY") or "").strip()

    if eff is not None and eff.gemini_api_key:
        return eff.gemini_api_key.strip()
    return (os.getenv("GEMINI_API_KEY") or "").strip()


def redact_llm_secrets(text: str, settings: Optional[BotSettings] = None) -> str:
    """Scrub configured API keys and bearer tokens from text before logging or Discord display."""
    if not text:
        return ""
    eff = settings or get_active_settings()
    secrets_to_scrub: set[str] = set()

    for env_key in ("GEMINI_API_KEY", "OPENAI_API_KEY", "DISCORD_BOT_TOKEN", "TTS_API_TOKEN"):
        val = (os.getenv(env_key) or "").strip()
        if len(val) >= 6:
            secrets_to_scrub.add(val)

    if eff is not None:
        for attr in ("gemini_api_key", "openai_api_key", "discord_bot_token", "tts_api_token"):
            val = str(getattr(eff, attr, "") or "").strip()
            if len(val) >= 6:
                secrets_to_scrub.add(val)

    try:
        for prof in load_all_profiles(eff).values():
            if prof.api_key_env:
                val = (os.getenv(prof.api_key_env) or "").strip()
                if len(val) >= 6:
                    secrets_to_scrub.add(val)
    except Exception:
        pass

    result = str(text)
    for sec in sorted(secrets_to_scrub, key=len, reverse=True):
        result = result.replace(sec, "[REDACTED]")

    result = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{8,}", r"\1[REDACTED]", result)
    return result
