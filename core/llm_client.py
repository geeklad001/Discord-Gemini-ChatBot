"""Unified Gemini async client wrapper with safety settings, cooldowns, and model fallback."""

import asyncio
import functools
import inspect
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Optional

import httpx
from google import genai
from google.genai import types

from core.config import BotSettings, current_bot_settings
from core.llm_profiles import (
    ModelProfile,
    get_active_settings,
    load_all_profiles,
    redact_llm_secrets,
    resolve_model_profile,
)
from core.openai_adapter import OpenAICompatHTTPError, generate_openai_compat
from core.video_qos import video_queue

_INVISIBLE_CHARS_RE = re.compile(r"[\s\u200b\u200c\u200d\u2060\ufeff]+")
_MODEL_COOLDOWN_UNTIL: dict[str, float] = {}

READ_ONLY_TOOL_NAMES = frozenset({
    "lookup_game_wiki",
    "query_todos",
    "boardgame_get_state",
    "boardgame_stats",
    "lifesim_atlas",
})


@dataclass
class _TurnToolLedger:
    """Turn-scoped tool execution ledger shared across fallback attempts."""

    executed: list[tuple[str, str, str]] = field(default_factory=list)
    idempotency_cache: dict[tuple[str, str], Any] = field(default_factory=dict)
    in_flight_count: int = 0
    side_effect_committed: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def in_flight_side_effect(self) -> bool:
        with self.lock:
            return self.in_flight_count > 0


def _is_read_only_tool(fn: Any) -> bool:
    return bool(
        getattr(fn, "_is_read_only", False)
        or getattr(fn, "__name__", "") in READ_ONLY_TOOL_NAMES
    )


def _canonicalize_tool_args(args: tuple, kwargs: dict) -> tuple[str, str]:
    payload = {"args": list(args), "kwargs": kwargs} if args else kwargs
    try:
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        canonical = repr((args, sorted(kwargs.items())))
    summary = canonical if len(canonical) <= 180 else canonical[:177] + "..."
    return canonical, summary


def _wrap_tool_for_ledger(fn: Any, ledger: _TurnToolLedger):
    """Wrap a callable tool with turn-scoped idempotency and side-effect tracking."""
    is_read_only = _is_read_only_tool(fn)
    tool_name = getattr(fn, "__name__", None) or repr(fn)

    def _before_call(args: tuple, kwargs: dict) -> tuple[bool, Any, tuple[str, str], str]:
        canonical_args, args_summary = _canonicalize_tool_args(args, kwargs)
        cache_key = (tool_name, canonical_args)
        if not is_read_only:
            with ledger.lock:
                if cache_key in ledger.idempotency_cache:
                    return True, ledger.idempotency_cache[cache_key], cache_key, args_summary
                ledger.in_flight_count += 1
        return False, None, cache_key, args_summary

    def _after_success(cache_key: tuple[str, str], args_summary: str, result: Any) -> None:
        result_str = str(result) if result is not None else ""
        with ledger.lock:
            if not is_read_only:
                ledger.idempotency_cache[cache_key] = result
            ledger.executed.append((tool_name, args_summary, result_str))

    def _on_error(args_summary: str, err: Exception) -> None:
        err_preview = f"❌ 執行發生例外：{type(err).__name__}: {err}"
        with ledger.lock:
            ledger.executed.append((tool_name, args_summary, err_preview))

    def _finalize_side_effect() -> None:
        if not is_read_only:
            with ledger.lock:
                ledger.side_effect_committed = True
                ledger.in_flight_count = max(0, ledger.in_flight_count - 1)

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def _async_wrapped(*args, **kwargs):
            hit, cached, cache_key, args_summary = _before_call(args, kwargs)
            if hit:
                return cached
            try:
                result = await fn(*args, **kwargs)
            except Exception as err:
                _on_error(args_summary, err)
                raise
            else:
                _after_success(cache_key, args_summary, result)
                return result
            finally:
                _finalize_side_effect()

        return _async_wrapped

    @functools.wraps(fn)
    def _sync_wrapped(*args, **kwargs):
        hit, cached, cache_key, args_summary = _before_call(args, kwargs)
        if hit:
            return cached
        try:
            result = fn(*args, **kwargs)
        except Exception as err:
            _on_error(args_summary, err)
            raise
        else:
            _after_success(cache_key, args_summary, result)
            return result
        finally:
            _finalize_side_effect()

    return _sync_wrapped


def _build_handoff_note(ledger: _TurnToolLedger, max_chars: int = 4000) -> str:
    lines = [
        "⚡【本回合系統已完成以下工具操作並寫入權威狀態，嚴禁重新呼叫工具，請直接根據結果自然回覆使用者】："
    ]
    with ledger.lock:
        entries = list(ledger.executed)
        still_in_flight = ledger.in_flight_count > 0

    if not entries and still_in_flight:
        lines.append("- （部分工具操作仍在背景收尾中，請勿重試操作，直接依現有資訊回覆。）")
    else:
        for idx, (tool_name, args_summary, result_preview) in enumerate(entries, start=1):
            lines.append(f"{idx}. `{tool_name}({args_summary})` ➔ {result_preview}")
        if still_in_flight:
            lines.append("- （另有工具操作仍在背景收尾中，請勿重試操作。）")

    note = "\n".join(lines)
    if len(note) > max_chars:
        note = note[: max_chars - 12] + "\n…（已截斷）"
    return note


def _append_handoff_to_user_turn(item: Any, handoff_note: str) -> tuple[Any, bool]:
    if isinstance(item, types.Content):
        if (item.role or "user") == "user":
            new_parts = list(item.parts or [])
            new_parts.append(types.Part.from_text(text=handoff_note))
            return item.model_copy(update={"parts": new_parts}), True
        return item, False

    if isinstance(item, dict):
        if item.get("role", "user") == "user":
            cloned = dict(item)
            if "parts" in cloned or "role" in cloned:
                parts = list(cloned.get("parts") or [])
                if parts and all(isinstance(p, str) for p in parts):
                    parts.append(handoff_note)
                elif parts and any(isinstance(p, types.Part) for p in parts):
                    parts.append(types.Part.from_text(text=handoff_note))
                else:
                    parts.append({"text": handoff_note})
                cloned["parts"] = parts
            elif "text" in cloned:
                cloned["text"] = f"{cloned['text']}\n\n{handoff_note}"
            else:
                cloned["parts"] = [{"text": handoff_note}]
            return cloned, True
        return item, False

    if isinstance(item, str):
        return f"{item}\n\n{handoff_note}", True

    return item, False


def _inject_handoff_into_contents(contents: Any, ledger: _TurnToolLedger) -> Any:
    handoff_note = _build_handoff_note(ledger)
    if isinstance(contents, str):
        return f"{contents}\n\n{handoff_note}"

    if isinstance(contents, (types.Content, dict)):
        updated, matched = _append_handoff_to_user_turn(contents, handoff_note)
        if matched:
            return updated
        return [contents, types.Content(role="user", parts=[types.Part.from_text(text=handoff_note)])]

    if isinstance(contents, (list, tuple)):
        cloned_list = list(contents)
        for idx in range(len(cloned_list) - 1, -1, -1):
            item = cloned_list[idx]
            if isinstance(item, types.Part):
                cloned_list.insert(idx + 1, types.Part.from_text(text=handoff_note))
                return cloned_list
            updated, matched = _append_handoff_to_user_turn(item, handoff_note)
            if matched:
                cloned_list[idx] = updated
                return cloned_list
        cloned_list.append(types.Content(role="user", parts=[types.Part.from_text(text=handoff_note)]))
        return cloned_list

    return [contents, types.Content(role="user", parts=[types.Part.from_text(text=handoff_note)])]


def _extract_usage_tokens(resp: Any) -> tuple[int, int, int]:
    """Safely extract prompt, output, and total token counts from a Gemini response."""
    usage = getattr(resp, "usage_metadata", None) if resp else None
    if usage is None:
        return 0, 0, 0
    try:
        prompt_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
    except (TypeError, ValueError):
        prompt_tok = 0
    try:
        output_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
    except (TypeError, ValueError):
        output_tok = 0
    try:
        total_tok = int(getattr(usage, "total_token_count", 0) or 0)
    except (TypeError, ValueError):
        total_tok = 0
    return prompt_tok, output_tok, total_tok


def _classify_llm_error(err: Exception) -> str:
    """Classify an LLM call exception into a telemetry outcome bucket."""
    if _is_rate_limit_error(err):
        return "429"
    if _is_not_found_error(err):
        return "404"
    if isinstance(err, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if _is_transient_unavailable_error(err):
        return "503"
    if _is_permanent_model_error(err):
        return "4xx"
    return "other"


def _record_telemetry_safe(
    *,
    model_name: str,
    context_label: str,
    outcome: str,
    fallback_triggered: bool,
    prompt_tokens: int = 0,
    output_tokens: int = 0,
    total_tokens: int = 0,
    latency_ms: int = 0,
) -> None:
    """Lazily record LLM telemetry to assistant_db without ever raising into caller."""
    try:
        import engines.assistant_db as assistant_db

        assistant_db.record_llm_telemetry(
            model_name=model_name,
            context_label=context_label,
            outcome=outcome,
            fallback_triggered=fallback_triggered,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
        )
    except Exception:
        pass


def reset_model_cooldowns() -> None:
    """Clear all recorded model rate-limit cooldowns (useful for reload or tests)."""
    _MODEL_COOLDOWN_UNTIL.clear()


def get_active_model_cooldowns() -> dict[str, float]:
    """Return remaining cooldown seconds keyed by model name (pruning expired entries)."""
    now = time.monotonic()
    expired = [m for m, until in _MODEL_COOLDOWN_UNTIL.items() if until <= now]
    for m in expired:
        _MODEL_COOLDOWN_UNTIL.pop(m, None)
    return {m: round(until - now, 1) for m, until in _MODEL_COOLDOWN_UNTIL.items()}


_RATE_LIMIT_RE = re.compile(
    r"(?:RESOURCE_EXHAUSTED|RATE[_\s-]?LIMIT|TOO MANY REQUESTS|QUOTA|"
    r"(?:HTTP|STATUS(?:[_\s]+CODE)?|CODE|ERROR)\s*[:=]?\s*429(?![0-9])|"
    r"(?<![0-9])429\s+(?:TOO MANY REQUESTS|RESOURCE_EXHAUSTED|RATE[_\s-]?LIMIT))"
)
_NOT_FOUND_RE = re.compile(
    r"(?:NOT[_\s-]?FOUND|"
    r"(?:HTTP|STATUS(?:[_\s]+CODE)?|CODE|ERROR)\s*[:=]?\s*404(?![0-9])|"
    r"(?<![0-9])404\s+NOT[_\s-]?FOUND)"
)


def has_llm_backend(gemini_client: Any, settings: Optional[BotSettings]) -> bool:
    """Return True when either a Gemini client or an OpenAI-compatible base URL is configured."""
    if gemini_client is not None:
        return True
    return bool(str(getattr(settings, "openai_base_url", "") or "").strip())


def _is_rate_limit_error(err: Exception) -> bool:
    code = getattr(err, "code", None) or getattr(err, "status_code", None)
    if code == 429:
        return True
    msg = str(err).upper()
    return bool(_RATE_LIMIT_RE.search(msg))


def _is_not_found_error(err: Exception) -> bool:
    code = getattr(err, "code", None) or getattr(err, "status_code", None)
    if code == 404:
        return True
    msg = str(err).upper()
    return bool(_NOT_FOUND_RE.search(msg))


def _is_permanent_model_error(err: Exception) -> bool:
    code = getattr(err, "code", None) or getattr(err, "status_code", None)
    if code in (400, 401, 403, 404, 422):
        return True
    if _is_not_found_error(err):
        return True
    msg = str(err).upper()
    return any(
        tok in msg
        for tok in (
            "400 INVALID_ARGUMENT",
            "INVALID_ARGUMENT",
            "PERMISSION_DENIED",
            "API_KEY_INVALID",
            "UNAUTHENTICATED",
            "GEMINI CLIENT 未初始化",
        )
    )


def _is_transient_unavailable_error(err: Exception) -> bool:
    if isinstance(err, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException, httpx.RequestError)):
        return True
    code = getattr(err, "code", None) or getattr(err, "status_code", None)
    if code in (500, 502, 503, 504):
        return True
    msg = str(err).upper()
    return any(
        tok in msg
        for tok in ("503", "UNAVAILABLE", "OVERLOADED", "HIGH DEMAND", "DEADLINE_EXCEEDED")
    )


def _extract_mime_type(media_obj) -> str:
    if media_obj is None:
        return ""
    if isinstance(media_obj, dict):
        mime = media_obj.get("mime_type") or media_obj.get("mimeType") or ""
    else:
        mime = getattr(media_obj, "mime_type", None) or getattr(media_obj, "mimeType", None) or ""
    return str(mime).strip().lower()


def _iter_content_parts(contents):
    if contents is None:
        return
    items = contents if isinstance(contents, (list, tuple)) else [contents]
    for item in items:
        if item is None or isinstance(item, str):
            continue
        if isinstance(item, dict):
            parts = item.get("parts")
            if isinstance(parts, (list, tuple)):
                for part in parts:
                    if part is not None:
                        yield part
            else:
                yield item
        else:
            parts = getattr(item, "parts", None)
            if isinstance(parts, (list, tuple)):
                for part in parts:
                    if part is not None:
                        yield part
            else:
                yield item


def _contents_has_unsupported_media_for_model(
    model_name: str,
    contents,
    settings: Optional[BotSettings] = None,
    *, profile: Optional[ModelProfile] = None,
) -> Optional[str]:
    """Return an unsupported-media reason when a model/profile cannot accept image/audio/video inputs."""
    profile = profile or resolve_model_profile(model_name, settings=settings)
    if profile.supports_vision and profile.supports_audio and profile.supports_video:
        return None

    for part in _iter_content_parts(contents):
        if isinstance(part, dict):
            inline_data = part.get("inline_data") or part.get("inlineData")
            file_data = part.get("file_data") or part.get("fileData")
        else:
            inline_data = getattr(part, "inline_data", None)
            file_data = getattr(part, "file_data", None)

        for src_label, media_obj in (("inline_data", inline_data), ("file_uri", file_data)):
            mime = _extract_mime_type(media_obj)
            if not mime:
                continue
            if mime.startswith("audio/") and not profile.supports_audio:
                return f"audio {src_label}"
            if mime.startswith("video/") and not profile.supports_video:
                return f"video {src_label}"
            if mime.startswith("image/") and not profile.supports_vision:
                return f"image {src_label}"

    return None


def _adapt_config_for_model(
    model_name: str,
    config: types.GenerateContentConfig,
) -> types.GenerateContentConfig:
    """Clone and adapt GenerateContentConfig for model-family compatibility."""
    if not isinstance(config, types.GenerateContentConfig):
        return config
    adapted = config.model_copy(deep=True)
    name_l = (model_name or "").strip().lower()

    tc = getattr(adapted, "thinking_config", None)
    # Legacy Gemini 2.0 / 2.5 and Gemma (< 4) models reject `thinking_level` with 400 INVALID_ARGUMENT
    if name_l.startswith(("gemini-2.5", "gemini-2.0")) or (
        name_l.startswith("gemma") and not name_l.startswith("gemma-4")
    ):
        if tc is not None and getattr(tc, "thinking_level", None) is not None:
            adapted.thinking_config = None
    elif name_l.startswith("gemma-4"):
        # Gemma 4 supports 'minimal' and 'high' thinking_level only; remap 'low'/'medium' -> 'minimal'
        if tc is not None and getattr(tc, "thinking_level", None) is not None:
            lvl = str(getattr(tc.thinking_level, "value", tc.thinking_level)).strip().lower()
            if lvl not in ("minimal", "high"):
                adapted.thinking_config = types.ThinkingConfig(thinking_level="minimal")

    # Avoid strict temperature=0.0 on Gemini 3+ / Gemma 4 / -latest models
    if name_l.startswith(("gemini-3", "gemini-4", "gemma-4")) or name_l.endswith("-latest"):
        if adapted.temperature is not None and adapted.temperature == 0.0:
            adapted.temperature = 0.1

    return adapted


def has_visible_text(text: Optional[str]) -> bool:
    """判斷模型輸出是否包含真實可見字元（排除純空白、純換行與零寬隱形字元）。"""
    if not text:
        return False
    return bool(_INVISIBLE_CHARS_RE.sub("", text))

DEFAULT_SAFETY_SETTINGS = [
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
        threshold=types.HarmBlockThreshold.BLOCK_NONE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
        threshold=types.HarmBlockThreshold.BLOCK_NONE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
        threshold=types.HarmBlockThreshold.BLOCK_NONE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
        threshold=types.HarmBlockThreshold.BLOCK_NONE,
    ),
]


def get_safety_settings(disable_safety_settings: bool = True) -> Optional[list[types.SafetySetting]]:
    """Return BLOCK_NONE safety settings when disabled, or None for API defaults."""
    return list(DEFAULT_SAFETY_SETTINGS) if disable_safety_settings else None


def sanitize_contents_for_gemini(
    contents,
    context_label: str = "AI",
    logger: Optional[logging.Logger] = None,
):
    """Ensure list-form Gemini contents never end with a model turn (prevents 400 INVALID_ARGUMENT)."""
    if not isinstance(contents, list):
        return contents

    sanitized = list(contents)
    while sanitized:
        last = sanitized[-1]
        last_role = (
            last.role
            if isinstance(last, types.Content)
            else (last.get("role") if isinstance(last, dict) else None)
        )
        if last_role == "model":
            sanitized.pop()
            if logger:
                logger.warning(
                    f"⚠️ ({context_label}) 偵測到送往 Gemini 的對話結尾為 model 回合，已自動裁剪以防止 400 錯誤。"
                )
        else:
            break
    return sanitized


async def generate_with_fallback(
    client: Optional[genai.Client],
    models_to_try: list[str],
    contents,
    config: types.GenerateContentConfig,
    timeout: float = 30.0,
    context_label: str = "AI",
    logger: Optional[logging.Logger] = None,
    final_fallback_model: Optional[str] = None,
    final_fallback_delay: float = 1.5,
    use_cooldown: bool = True,
    cooldown_seconds: float = 45.0,
    not_found_cooldown_seconds: float = 600.0,
    unavailable_cooldown_seconds: float = 30.0,
    settings: Optional[BotSettings] = None,
    video_inference: bool = False,
    background_profile: Optional[ModelProfile] = None,
) -> tuple[Any, str]:
    """Call Gemini or OpenAI-compatible backends asynchronously with timeout protection, cooldowns, media filter, and fallback."""
    eff_settings = settings or current_bot_settings.get() or get_active_settings()
    prepared_contents = sanitize_contents_for_gemini(
        contents,
        context_label=context_label,
        logger=logger,
    )
    if isinstance(prepared_contents, list) and not prepared_contents:
        raise ValueError(f"({context_label}) 對話內容不包含有效的 user 回合，無法向 AI 請求。")

    deduped_models = list(dict.fromkeys(m.strip() for m in models_to_try if m and m.strip()))
    now = time.monotonic()
    if use_cooldown:
        active_models = [m for m in deduped_models if _MODEL_COOLDOWN_UNTIL.get(m, 0.0) <= now]
        cooled_models = [m for m in deduped_models if _MODEL_COOLDOWN_UNTIL.get(m, 0.0) > now]
        ordered_models = active_models + cooled_models if active_models else deduped_models
    else:
        ordered_models = deduped_models

    last_error: Optional[Exception] = None
    permanent_failed: set[str] = set()
    skipped_media: list[str] = []

    ledger: Optional[_TurnToolLedger] = None
    wrapped_tools: Optional[list] = None
    if isinstance(config, types.GenerateContentConfig) and getattr(config, "tools", None):
        raw_tools = list(config.tools)
        if any(callable(t) and not isinstance(t, types.Tool) for t in raw_tools):
            ledger = _TurnToolLedger()
            wrapped_tools = [
                _wrap_tool_for_ledger(t, ledger)
                if (callable(t) and not isinstance(t, types.Tool))
                else t
                for t in raw_tools
            ]

    def _apply_profile_overrides_to_gemini_config(
        call_cfg: types.GenerateContentConfig,
        prof: ModelProfile,
    ) -> types.GenerateContentConfig:
        if not isinstance(call_cfg, types.GenerateContentConfig):
            return call_cfg
        if prof.temperature is not None:
            call_cfg.temperature = prof.temperature
        if prof.top_p is not None:
            call_cfg.top_p = prof.top_p
        if prof.max_tokens is not None:
            call_cfg.max_output_tokens = prof.max_tokens
        return call_cfg

    # Use one immutable view of JSON and SQLite overrides across the fallback chain.
    profiles = await asyncio.to_thread(load_all_profiles, eff_settings)

    def resolve_attempt(name: str) -> ModelProfile:
        profile = resolve_model_profile(name, settings=eff_settings, profiles=profiles)
        if background_profile is not None and (
            profile != background_profile or video_queue().paused or video_queue().foreground
            or eff_settings is None or eff_settings.primary_model != name
        ):
            raise RuntimeError("Background model profile changed")
        return profile

    async def _try_single_model(
        model_name: str,
        *,
        attempt_idx: int = 0,
        is_final_pass: bool = False,
    ) -> Optional[Any]:
        nonlocal last_error
        profile = resolve_attempt(model_name)
        unsupported_media = _contents_has_unsupported_media_for_model(
            model_name,
            prepared_contents,
            profile=profile,
        )
        if unsupported_media is not None:
            skipped_media.append(f"{model_name} ({unsupported_media})")
            if logger:
                logger.info(f"⏭️ ({context_label}) 跳過 {model_name}（此請求含 {unsupported_media}）")
            return None

        is_fallback_attempt = attempt_idx > 0 or is_final_pass
        if is_fallback_attempt and ledger is not None and ledger.in_flight_side_effect:
            for _ in range(40):
                if not ledger.in_flight_side_effect:
                    break
                await asyncio.sleep(0.05)

        t0 = time.monotonic()
        try:
            if logger:
                suffix = "（最終保底）" if is_final_pass else ""
                backend_tag = " [OpenAI-Compat]" if profile.backend == "openai_compat" else ""
                logger.info(f"🤖 ({context_label}) 正在向 {model_name}{backend_tag} 請求回答{suffix}...")

            call_contents = list(prepared_contents) if isinstance(prepared_contents, list) else prepared_contents
            if profile.backend == "openai_compat":
                call_config = config.model_copy(deep=True) if isinstance(config, types.GenerateContentConfig) else config
            else:
                call_config = _adapt_config_for_model(profile.model, config)
                call_config = _apply_profile_overrides_to_gemini_config(call_config, profile)

            if ledger is not None:
                if is_fallback_attempt and (ledger.side_effect_committed or ledger.in_flight_side_effect):
                    call_config.tools = None
                    if getattr(call_config, "tool_config", None) is not None:
                        call_config.tool_config = None
                    call_contents = _inject_handoff_into_contents(call_contents, ledger)
                    if logger:
                        logger.info(
                            f"🛡️ ({context_label}) 本回合已執行副作用工具，"
                            f"切換 {model_name} 時已移除 tools 並注入權威執行結果交接。"
                        )
                elif wrapped_tools is not None:
                    call_config.tools = list(wrapped_tools)

            eff_timeout = float(profile.timeout if profile.timeout is not None else timeout)
            t0 = time.monotonic()
            if profile.backend == "openai_compat":
                if video_inference:
                    # Isolate small vision batches from the normal chat generation budget.
                    extra = dict(profile.extra_body)
                    if profile.model.lower().startswith("muse-glimmer"):
                        extra["reasoning_effort"] = "low"
                    elif profile.model.lower().startswith("qwen"):
                        extra["reasoning_budget_tokens"] = 64
                        extra["chat_template_kwargs"] = {
                            **(extra.get("chat_template_kwargs") or {}), "enable_thinking": False,
                        }
                    output_limit = call_config.max_output_tokens
                    if output_limit:
                        extra.pop("max_tokens", None)
                        profile = replace(profile, max_tokens=min(output_limit, profile.max_tokens or output_limit))
                    profile = replace(profile, extra_body=extra)
                for attempt in range(2):
                    try:
                        with video_queue().chatting():
                            resp = await generate_openai_compat(
                                profile,
                                call_contents,
                                call_config,
                                timeout=eff_timeout,
                                settings=eff_settings,
                                logger=logger,
                                **({"autoload": False} if background_profile is not None else {}),
                            )
                        break
                    except OpenAICompatHTTPError as exc:
                        if background_profile is not None or not video_inference or attempt or not exc.model_load_failed:
                            raise
                        if logger:
                            logger.warning("影片模型 %s 載入失敗，稍後重試一次", model_name)
                        await asyncio.sleep(1.5)
                        await video_queue().idle.wait()
            else:
                if client is None:
                    raise OpenAICompatHTTPError(
                        401,
                        f"Gemini Client 未初始化，無法呼叫 Gemini 模型 {profile.model}",
                    )
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=profile.model,
                        contents=call_contents,
                        config=call_config,
                    ),
                    timeout=eff_timeout,
                )
            latency_ms = max(0, int((time.monotonic() - t0) * 1000))
            prompt_tok, output_tok, total_tok = _extract_usage_tokens(resp)
            if resp and has_visible_text(resp.text):
                if use_cooldown:
                    _MODEL_COOLDOWN_UNTIL.pop(model_name, None)
                await asyncio.to_thread(
                    _record_telemetry_safe,
                    model_name=model_name,
                    context_label=context_label,
                    outcome="success",
                    fallback_triggered=is_fallback_attempt,
                    prompt_tokens=prompt_tok,
                    output_tokens=output_tok,
                    total_tokens=total_tok,
                    latency_ms=latency_ms,
                )
                from core.chat.turn_log import current_turn

                turn = current_turn.get()
                if turn is not None:
                    turn.backend = profile.backend
                return resp

            await asyncio.to_thread(
                _record_telemetry_safe,
                model_name=model_name,
                context_label=context_label,
                outcome="empty_response",
                fallback_triggered=is_fallback_attempt,
                prompt_tokens=prompt_tok,
                output_tokens=output_tok,
                total_tokens=total_tok,
                latency_ms=latency_ms,
            )
            finish_reason = None
            if resp and getattr(resp, "candidates", None):
                finish_reason = getattr(resp.candidates[0], "finish_reason", None)
            usage = getattr(resp, "usage_metadata", None) if resp else None
            thoughts_tok = getattr(usage, "thoughts_token_count", 0) if usage else 0
            out_tok = getattr(usage, "candidates_token_count", 0) if usage else 0
            raw_len = len(resp.text) if (resp and resp.text) else 0
            empty_err = RuntimeError(
                f"模型 {model_name} 回傳空白或純不可見字元內容 "
                f"(finish_reason={finish_reason}, thoughts_tokens={thoughts_tok}, "
                f"output_tokens={out_tok}, raw_len={raw_len})"
            )
            last_error = empty_err
            if logger and not is_final_pass:
                logger.warning(f"⚠️ ({context_label}) {empty_err}，自動嘗試下一個備用模型...")
            return None
        except Exception as err:
            latency_ms = max(0, int((time.monotonic() - t0) * 1000))
            await asyncio.to_thread(
                _record_telemetry_safe,
                model_name=model_name,
                context_label=context_label,
                outcome=_classify_llm_error(err),
                fallback_triggered=is_fallback_attempt,
                latency_ms=latency_ms,
            )
            last_error = err
            if _is_permanent_model_error(err):
                permanent_failed.add(model_name)
                if use_cooldown and _is_not_found_error(err):
                    _MODEL_COOLDOWN_UNTIL[model_name] = time.monotonic() + not_found_cooldown_seconds
            elif use_cooldown and _is_rate_limit_error(err):
                cd = cooldown_seconds
                if isinstance(err, OpenAICompatHTTPError) and err.retry_after and err.retry_after > 0:
                    cd = min(300.0, max(cooldown_seconds, float(err.retry_after)))
                _MODEL_COOLDOWN_UNTIL[model_name] = time.monotonic() + cd
            elif use_cooldown and _is_transient_unavailable_error(err):
                _MODEL_COOLDOWN_UNTIL[model_name] = time.monotonic() + unavailable_cooldown_seconds
            if logger and not is_final_pass:
                err_desc = redact_llm_secrets(str(err) or type(err).__name__, eff_settings)
                retry_note = "，自動嘗試下一個備用模型..." if attempt_idx + 1 < len(ordered_models) else ""
                logger.warning(f"⚠️ ({context_label}) 模型 {model_name} 無法回應 ({err_desc}){retry_note}")
            return None

    for attempt_idx, model_name in enumerate(ordered_models):
        resp = await _try_single_model(model_name, attempt_idx=attempt_idx)
        if resp is not None:
            return resp, model_name

    final_name = (final_fallback_model or "").strip()
    if final_name and final_name not in permanent_failed:
        if (
            final_fallback_delay > 0
            and ordered_models
            and _contents_has_unsupported_media_for_model(
                final_name,
                prepared_contents,
                profile=resolve_attempt(final_name),
            )
            is None
        ):
            await asyncio.sleep(final_fallback_delay)
        resp = await _try_single_model(
            final_name,
            attempt_idx=len(ordered_models),
            is_final_pass=True,
        )
        if resp is not None:
            return resp, final_name

    if last_error:
        raise last_error
    if skipped_media:
        raise RuntimeError(
            f"({context_label}) 所有候選模型皆因不支援多媒體格式而跳過：{', '.join(skipped_media)}"
        )
    raise RuntimeError(f"({context_label}) 所有模型皆無法回應。")
