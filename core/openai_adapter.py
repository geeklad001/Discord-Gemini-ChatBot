"""OpenAI-compatible async adapter using httpx: message/tool conversion, per-model payload merging, and tool loop."""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
import re
import time
import types as py_types
import typing
from dataclasses import dataclass, field
from typing import Any, Literal, Optional, Union, get_args, get_origin

import httpx
from google.genai import types

from core.config import BotSettings
from core.llm_profiles import (
    ModelProfile,
    get_active_settings,
    redact_llm_secrets,
    resolve_profile_api_key,
    validate_base_url,
)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_ARRAY_PROMPT_RE = re.compile(
    r"(?:json\s*陣列|json\s*array|格式如下[：:]\s*\[|以\s*\[\s*\{)",
    re.IGNORECASE,
)


class OpenAICompatHTTPError(Exception):
    """HTTP error returned by an OpenAI-compatible endpoint."""

    def __init__(self, status_code: int, message: str, retry_after: Optional[float] = None):
        self.status_code = int(status_code)
        self.code = int(status_code)
        self.message = str(message)
        self.retry_after = retry_after
        super().__init__(f"HTTP {self.status_code}: {self.message}")

    @property
    def model_load_failed(self) -> bool:
        return self.status_code in (500, 503) and "failed to load" in self.message.lower()


@dataclass
class _OpenAIUsageMetadata:
    prompt_token_count: int = 0
    candidates_token_count: int = 0
    total_token_count: int = 0
    thoughts_token_count: int = 0


@dataclass
class _OpenAICandidate:
    finish_reason: Optional[str] = None


@dataclass
class OpenAICompatResponse:
    """Duck-typed response matching google-genai GenerateContentResponse attributes."""

    text: str
    candidates: list[_OpenAICandidate] = field(default_factory=list)
    usage_metadata: _OpenAIUsageMetadata = field(default_factory=_OpenAIUsageMetadata)
    raw: Optional[dict[str, Any]] = None


def strip_think_blocks(text: str) -> str:
    """Remove `<think>...</think>` reasoning blocks when enabled on the model profile."""
    if not text:
        return ""
    return _THINK_BLOCK_RE.sub("", text).strip()


def _extract_system_instruction_text(system_instruction: Any) -> str:
    if system_instruction is None:
        return ""
    if isinstance(system_instruction, str):
        return system_instruction.strip()
    if isinstance(system_instruction, (list, tuple)):
        parts = [_extract_system_instruction_text(item) for item in system_instruction]
        return "\n".join(p for p in parts if p).strip()
    if isinstance(system_instruction, dict):
        if "text" in system_instruction:
            return str(system_instruction.get("text") or "").strip()
        if "parts" in system_instruction:
            return _extract_system_instruction_text(system_instruction.get("parts"))
        return ""
    parts_attr = getattr(system_instruction, "parts", None)
    if parts_attr is not None:
        return _extract_system_instruction_text(parts_attr)
    text_attr = getattr(system_instruction, "text", None)
    if text_attr is not None:
        return str(text_attr).strip()
    return str(system_instruction).strip()


def _is_part_like(item: Any) -> bool:
    if isinstance(item, types.Part):
        return True
    if isinstance(item, dict) and "role" not in item and "parts" not in item:
        return any(k in item for k in ("text", "inline_data", "inlineData", "file_data", "fileData"))
    return False


_AUDIO_MIME_FORMAT_MAP = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "audio/opus": "ogg",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/webm": "webm",
}


def _extract_part_items(
    part: Any,
    text_buf: list[str],
    media_blocks: list[dict[str, Any]],
    *,
    supports_audio: bool = False,
    supports_video: bool = False,
) -> None:
    if part is None:
        return
    if isinstance(part, str):
        if part:
            text_buf.append(part)
        return

    if isinstance(part, dict):
        txt = part.get("text")
        inline_data = part.get("inline_data") or part.get("inlineData")
        file_data = part.get("file_data") or part.get("fileData")
    else:
        txt = getattr(part, "text", None)
        inline_data = getattr(part, "inline_data", None)
        file_data = getattr(part, "file_data", None)

    if txt:
        text_buf.append(str(txt))

    if inline_data is not None:
        if isinstance(inline_data, dict):
            mime = str(inline_data.get("mime_type") or inline_data.get("mimeType") or "").strip().lower()
            raw_data = inline_data.get("data")
        else:
            mime = str(
                getattr(inline_data, "mime_type", None) or getattr(inline_data, "mimeType", None) or ""
            ).strip().lower()
            raw_data = getattr(inline_data, "data", None)

        if mime.startswith("image/") and raw_data:
            if isinstance(raw_data, (bytes, bytearray)):
                b64 = base64.b64encode(bytes(raw_data)).decode("ascii")
            else:
                b64 = str(raw_data)
            media_blocks.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64}"},
                }
            )
        elif mime.startswith("audio/"):
            if supports_audio and raw_data:
                if isinstance(raw_data, (bytes, bytearray)):
                    b64 = base64.b64encode(bytes(raw_data)).decode("ascii")
                else:
                    b64 = str(raw_data)
                fmt = _AUDIO_MIME_FORMAT_MAP.get(mime, mime.split("/", 1)[-1] or "wav")
                media_blocks.append(
                    {
                        "type": "input_audio",
                        "input_audio": {"data": b64, "format": fmt},
                    }
                )
            else:
                text_buf.append(f"[使用者附加了音訊檔（{mime}），目前模型不支援直接解析]")
        elif mime.startswith("video/"):
            if not supports_video:
                text_buf.append(f"[使用者附加了影片檔（{mime}），目前模型不支援直接解析]")

    if file_data is not None:
        if isinstance(file_data, dict):
            mime = str(file_data.get("mime_type") or file_data.get("mimeType") or "").strip().lower()
            uri = str(file_data.get("file_uri") or file_data.get("fileUri") or "").strip()
        else:
            mime = str(
                getattr(file_data, "mime_type", None) or getattr(file_data, "mimeType", None) or ""
            ).strip().lower()
            uri = str(
                getattr(file_data, "file_uri", None) or getattr(file_data, "fileUri", None) or ""
            ).strip()

        if mime.startswith("image/") and uri:
            media_blocks.append({"type": "image_url", "image_url": {"url": uri}})
        elif uri:
            text_buf.append(f"[附件: {uri}]")


def _build_openai_message(
    role: str,
    parts: list[Any],
    *,
    supports_audio: bool = False,
    supports_video: bool = False,
) -> Optional[dict[str, Any]]:
    text_buf: list[str] = []
    media_blocks: list[dict[str, Any]] = []
    for p in parts:
        _extract_part_items(
            p,
            text_buf,
            media_blocks,
            supports_audio=supports_audio,
            supports_video=supports_video,
        )

    text_joined = "\n".join(t for t in text_buf if t).strip()
    if media_blocks:
        blocks: list[dict[str, Any]] = []
        if text_joined:
            blocks.append({"type": "text", "text": text_joined})
        blocks.extend(media_blocks)
        return {"role": role, "content": blocks}

    if text_joined:
        return {"role": role, "content": text_joined}
    return None


def convert_gemini_contents_to_openai_messages(
    contents: Any,
    system_instruction: Any = None,
    system_role: str = "system",
    *,
    supports_audio: bool = False,
    supports_video: bool = False,
) -> list[dict[str, Any]]:
    """Convert Gemini contents (`str`, `Content`, `dict`, `list[Part]`, `list[Content]`) into OpenAI messages."""
    messages: list[dict[str, Any]] = []

    sys_text = _extract_system_instruction_text(system_instruction)
    if sys_text:
        role_name = (system_role or "system").strip().lower()
        if role_name not in ("system", "developer", "user"):
            role_name = "system"
        messages.append({"role": role_name, "content": sys_text})

    if contents is None:
        return messages

    if isinstance(contents, str):
        if contents.strip():
            messages.append({"role": "user", "content": contents})
        return messages

    if isinstance(contents, (types.Content, dict)):
        items = [contents]
    elif isinstance(contents, (list, tuple)):
        if contents and all(_is_part_like(item) for item in contents):
            msg = _build_openai_message(
                "user",
                list(contents),
                supports_audio=supports_audio,
                supports_video=supports_video,
            )
            if msg is not None:
                messages.append(msg)
            return messages
        items = list(contents)
    else:
        items = [contents]

    for item in items:
        if item is None:
            continue
        if isinstance(item, str):
            if item.strip():
                messages.append({"role": "user", "content": item})
            continue
        if _is_part_like(item):
            msg = _build_openai_message(
                "user",
                [item],
                supports_audio=supports_audio,
                supports_video=supports_video,
            )
            if msg is not None:
                messages.append(msg)
            continue

        if isinstance(item, dict):
            raw_role = str(item.get("role") or "user").strip().lower()
            if "parts" in item:
                parts = list(item.get("parts") or [])
            elif "text" in item:
                parts = [{"text": item.get("text")}]
            else:
                parts = []
        else:
            raw_role = str(getattr(item, "role", None) or "user").strip().lower()
            parts = list(getattr(item, "parts", None) or [])

        openai_role = "assistant" if raw_role == "model" else ("system" if raw_role == "system" else "user")
        msg = _build_openai_message(
            openai_role,
            parts,
            supports_audio=supports_audio,
            supports_video=supports_video,
        )
        if msg is not None:
            messages.append(msg)

    return messages


def _parse_docstring_param_descriptions(doc: str) -> dict[str, str]:
    """Extract parameter descriptions from Google-style Args or Sphinx :param: docstrings."""
    descs: dict[str, str] = {}
    if not doc:
        return descs

    in_args = False
    for raw_line in doc.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        sphinx_m = re.match(r"^:param\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+)$", stripped)
        if sphinx_m:
            descs[sphinx_m.group(1)] = sphinx_m.group(2).strip()
            continue
        if stripped.lower() in ("args:", "arguments:", "parameters:"):
            in_args = True
            continue
        if stripped.lower() in ("returns:", "return:", "raises:", "example:", "examples:"):
            in_args = False
            continue
        if in_args:
            arg_m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\s*\([^)]*\))?\s*:\s*(.+)$", stripped)
            if arg_m:
                descs[arg_m.group(1)] = arg_m.group(2).strip()
    return descs


def _annotation_to_json_schema(ann: Any) -> dict[str, Any]:
    if ann is inspect.Parameter.empty or ann is Any:
        return {"type": "string"}
    if ann is str:
        return {"type": "string"}
    if ann is int:
        return {"type": "integer"}
    if ann is float:
        return {"type": "number"}
    if ann is bool:
        return {"type": "boolean"}
    if ann is list:
        return {"type": "array", "items": {"type": "string"}}
    if ann is dict:
        return {"type": "object"}

    origin = get_origin(ann)
    args = get_args(ann)

    if origin in (Union, getattr(py_types, "UnionType", object())):
        non_none = [a for a in args if a is not type(None)]
        if len(non_none) == 1:
            return _annotation_to_json_schema(non_none[0])
        if non_none:
            return {"anyOf": [_annotation_to_json_schema(a) for a in non_none]}
        return {"type": "string"}

    if origin is Literal:
        vals = list(args)
        val_type = "string"
        if vals and all(isinstance(v, bool) for v in vals):
            val_type = "boolean"
        elif vals and all(isinstance(v, int) for v in vals):
            val_type = "integer"
        elif vals and all(isinstance(v, (int, float)) for v in vals):
            val_type = "number"
        return {"type": val_type, "enum": vals}

    if origin in (list, tuple, set, frozenset):
        item_schema = _annotation_to_json_schema(args[0]) if args else {"type": "string"}
        return {"type": "array", "items": item_schema}

    if origin is dict:
        return {"type": "object"}

    return {"type": "string"}


def python_callable_to_openai_tool(fn: Any) -> dict[str, Any]:
    """Convert a Python callable tool (with type hints and docstring) into an OpenAI function tool schema."""
    name = getattr(fn, "__name__", None) or "tool"
    doc = inspect.getdoc(fn) or ""
    param_descs = _parse_docstring_param_descriptions(doc)

    try:
        hints = typing.get_type_hints(fn)
    except Exception:
        hints = dict(getattr(fn, "__annotations__", {}) or {})

    sig = inspect.signature(fn)
    properties: dict[str, Any] = {}
    required: list[str] = []

    for param_name, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        ann = hints.get(param_name, param.annotation)
        prop_schema = _annotation_to_json_schema(ann)
        if param_name in param_descs:
            prop_schema["description"] = param_descs[param_name][:300]
        properties[param_name] = prop_schema
        if param.default is inspect.Parameter.empty:
            required.append(param_name)

    return {
        "type": "function",
        "function": {
            "name": name,
            "description": (doc or name)[:1024],
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def _schema_expects_array(schema: Any) -> bool:
    if schema is None:
        return False
    if isinstance(schema, dict):
        t = str(schema.get("type") or "").strip().lower()
        return t == "array"
    t_attr = getattr(schema, "type", None)
    if t_attr is not None:
        t_val = str(getattr(t_attr, "value", t_attr)).strip().lower()
        if t_val == "array" or t_val.endswith(".array"):
            return True
    return False


def _should_use_json_object_mode(
    profile: ModelProfile,
    messages: list[dict[str, Any]],
    config: Any,
) -> bool:
    if not profile.supports_json_mode:
        return False
    if getattr(config, "response_mime_type", None) != "application/json":
        return False

    if _schema_expects_array(getattr(config, "response_schema", None)):
        return False
    if _schema_expects_array(getattr(config, "response_json_schema", None)):
        return False

    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str) and _ARRAY_PROMPT_RE.search(content):
            return False
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    if _ARRAY_PROMPT_RE.search(str(block.get("text") or "")):
                        return False
    return True


def build_openai_payload(
    profile: ModelProfile,
    messages: list[dict[str, Any]],
    config: Any,
    tools_schema: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Build OpenAI `/chat/completions` JSON payload merging caller config with per-model profile overrides."""
    payload: dict[str, Any] = {
        "model": profile.model,
        "messages": list(messages),
    }

    temperature = profile.temperature if profile.temperature is not None else getattr(config, "temperature", None)
    if temperature is not None:
        payload["temperature"] = float(temperature)

    top_p = profile.top_p if profile.top_p is not None else getattr(config, "top_p", None)
    if top_p is not None:
        payload["top_p"] = float(top_p)

    max_tokens = profile.max_tokens if profile.max_tokens is not None else getattr(config, "max_output_tokens", None)
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)

    if profile.presence_penalty is not None:
        payload["presence_penalty"] = float(profile.presence_penalty)
    if profile.frequency_penalty is not None:
        payload["frequency_penalty"] = float(profile.frequency_penalty)
    if profile.reasoning_effort:
        payload["reasoning_effort"] = str(profile.reasoning_effort).strip().lower()

    if tools_schema and profile.supports_tools:
        payload["tools"] = list(tools_schema)
        payload["tool_choice"] = "auto"

    if _should_use_json_object_mode(profile, messages, config):
        payload["response_format"] = {"type": "json_object"}

    if profile.extra_body:
        for k, v in profile.extra_body.items():
            if k not in ("model", "messages"):
                payload[k] = v

    return payload


def _extract_http_error_message(resp: httpx.Response, settings: Optional[BotSettings]) -> tuple[str, Optional[float]]:
    raw_msg = ""
    try:
        body = resp.json()
        if isinstance(body, dict):
            err_obj = body.get("error")
            if isinstance(err_obj, dict):
                raw_msg = str(err_obj.get("message") or err_obj.get("detail") or err_obj)
            elif err_obj:
                raw_msg = str(err_obj)
            elif "detail" in body:
                raw_msg = str(body["detail"])
            elif "message" in body:
                raw_msg = str(body["message"])
    except Exception:
        pass

    if not raw_msg:
        raw_msg = (getattr(resp, "text", "") or "").strip()[:300] or f"OpenAI-compatible error {resp.status_code}"

    retry_after: Optional[float] = None
    headers = getattr(resp, "headers", None)
    if headers:
        raw_ra = headers.get("retry-after") or headers.get("Retry-After")
        if raw_ra:
            try:
                retry_after = float(str(raw_ra).strip())
            except ValueError:
                retry_after = None

    return redact_llm_secrets(raw_msg, settings)[:300], retry_after


def _extract_choice_text(raw_content: Any) -> str:
    if raw_content is None:
        return ""
    if isinstance(raw_content, str):
        return raw_content
    if isinstance(raw_content, list):
        parts: list[str] = []
        for item in raw_content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if "text" in item:
                    parts.append(str(item.get("text") or ""))
                elif item.get("type") == "text" and "content" in item:
                    parts.append(str(item.get("content") or ""))
        return "".join(parts)
    return str(raw_content)


async def generate_openai_compat(
    profile: ModelProfile,
    contents: Any,
    config: Any,
    *,
    timeout: float = 45.0,
    settings: Optional[BotSettings] = None,
    logger: Optional[logging.Logger] = None,
    autoload: bool = True,
) -> OpenAICompatResponse:
    """Execute an async chat completion (with up to 6 tool-call rounds) against an OpenAI-compatible API."""
    eff_settings = settings or get_active_settings()
    raw_base_url = profile.base_url or (getattr(eff_settings, "openai_base_url", "") if eff_settings else "")
    base_url = validate_base_url(raw_base_url)
    if not base_url:
        raise ValueError(f"模型設定檔 `{profile.profile_id}` 尚未設定有效的 OpenAI 相容端點 base_url。")

    api_key = resolve_profile_api_key(profile, eff_settings)
    eff_timeout = float(profile.timeout if profile.timeout is not None else timeout)
    deadline = time.monotonic() + eff_timeout

    messages = convert_gemini_contents_to_openai_messages(
        contents,
        system_instruction=getattr(config, "system_instruction", None),
        system_role=profile.system_role,
        supports_audio=bool(profile.supports_audio),
        supports_video=bool(profile.supports_video),
    )

    tool_map: dict[str, Any] = {}
    tools_schema: list[dict[str, Any]] = []
    raw_tools = getattr(config, "tools", None) or []
    if profile.supports_tools:
        for tool in raw_tools:
            if callable(tool) and not isinstance(tool, types.Tool):
                tname = getattr(tool, "__name__", None) or repr(tool)
                tool_map[tname] = tool
                tools_schema.append(python_callable_to_openai_tool(tool))

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    if not autoload:
        endpoint += "?autoload=false"
    prompt_tok_total = 0
    completion_tok_total = 0
    total_tok_total = 0

    max_tool_rounds = 6
    async with httpx.AsyncClient(timeout=eff_timeout) as client:
        for round_idx in range(max_tool_rounds + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0.1:
                raise asyncio.TimeoutError(f"OpenAI-compatible request timed out after {eff_timeout:.1f}s")

            allow_tools_this_round = bool(tools_schema) and round_idx < max_tool_rounds
            payload = build_openai_payload(
                profile,
                messages,
                config,
                tools_schema=tools_schema if allow_tools_this_round else None,
            )

            resp = await client.post(
                endpoint,
                headers=headers,
                json=payload,
                timeout=min(eff_timeout, remaining),
            )
            if int(resp.status_code) >= 400:
                err_msg, retry_after = _extract_http_error_message(resp, eff_settings)
                raise OpenAICompatHTTPError(resp.status_code, err_msg, retry_after=retry_after)

            data = resp.json()
            usage = data.get("usage") if isinstance(data, dict) else None
            if isinstance(usage, dict):
                p_tok = int(usage.get("prompt_tokens") or 0)
                c_tok = int(usage.get("completion_tokens") or 0)
                t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
                prompt_tok_total += p_tok
                completion_tok_total += c_tok
                total_tok_total += t_tok

            choices = data.get("choices") if isinstance(data, dict) else None
            if not isinstance(choices, list) or not choices:
                return OpenAICompatResponse(
                    text="",
                    candidates=[_OpenAICandidate(finish_reason=None)],
                    usage_metadata=_OpenAIUsageMetadata(
                        prompt_token_count=prompt_tok_total,
                        candidates_token_count=completion_tok_total,
                        total_token_count=total_tok_total,
                    ),
                    raw=data if isinstance(data, dict) else None,
                )

            choice0 = choices[0] if isinstance(choices[0], dict) else {}
            finish_reason = choice0.get("finish_reason")
            msg_obj = choice0.get("message") if isinstance(choice0.get("message"), dict) else {}
            tool_calls = msg_obj.get("tool_calls") or []

            if tool_calls and tool_map and allow_tools_this_round:
                messages.append(
                    {
                        "role": "assistant",
                        "content": msg_obj.get("content") or "",
                        "tool_calls": tool_calls,
                    }
                )
                for idx, tc in enumerate(tool_calls):
                    if not isinstance(tc, dict):
                        continue
                    tc_id = str(tc.get("id") or f"call_{round_idx}_{idx}")
                    fn_info = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    fn_name = str(fn_info.get("name") or "").strip()
                    raw_args = fn_info.get("arguments")
                    parsed_args: dict[str, Any] = {}
                    arg_parse_err: Optional[str] = None
                    if isinstance(raw_args, dict):
                        parsed_args = raw_args
                    elif isinstance(raw_args, str) and raw_args.strip():
                        try:
                            loaded = json.loads(raw_args)
                            if isinstance(loaded, dict):
                                parsed_args = loaded
                            else:
                                arg_parse_err = "工具參數必須為 JSON 物件"
                        except json.JSONDecodeError as exc:
                            arg_parse_err = f"工具參數 JSON 解析失敗: {exc}"

                    target_fn = tool_map.get(fn_name)
                    if arg_parse_err:
                        tool_output = f"❌ {arg_parse_err}"
                    elif target_fn is None:
                        tool_output = f"❌ 找不到工具：{fn_name}"
                    else:
                        try:
                            if inspect.iscoroutinefunction(target_fn):
                                tool_output = await target_fn(**parsed_args)
                            else:
                                tool_output = await asyncio.to_thread(target_fn, **parsed_args)
                        except Exception as exc:
                            if logger:
                                logger.warning(f"⚠️ OpenAI 工具 {fn_name} 執行失敗: {exc}")
                            tool_output = f"❌ 工具執行失敗：{type(exc).__name__}: {exc}"

                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "name": fn_name,
                            "content": "" if tool_output is None else str(tool_output),
                        }
                    )
                continue

            raw_text = _extract_choice_text(msg_obj.get("content"))
            final_text = strip_think_blocks(raw_text) if profile.strip_think_tags else raw_text.strip()
            return OpenAICompatResponse(
                text=final_text,
                candidates=[_OpenAICandidate(finish_reason=finish_reason)],
                usage_metadata=_OpenAIUsageMetadata(
                    prompt_token_count=prompt_tok_total,
                    candidates_token_count=completion_tok_total,
                    total_token_count=total_tok_total,
                ),
                raw=data if isinstance(data, dict) else None,
            )

    raise RuntimeError(f"模型 {profile.model} 工具呼叫超過最大輪數上限。")


async def list_openai_models(base_url: str, api_key: str = "", timeout: float = 8.0) -> list[str]:
    """Fetch available model IDs from `{base_url}/models` on an OpenAI-compatible server."""
    clean_base = validate_base_url(base_url)
    if not clean_base:
        return []
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(f"{clean_base}/models", headers=headers)
        if int(resp.status_code) >= 400:
            err_msg, _ = _extract_http_error_message(resp, None)
            raise OpenAICompatHTTPError(resp.status_code, err_msg)
        data = resp.json()

    items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    model_ids: list[str] = []
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                mid = str(item["id"]).strip()
                if mid and mid not in model_ids:
                    model_ids.append(mid)
            elif isinstance(item, str) and item.strip():
                mid = item.strip()
                if mid not in model_ids:
                    model_ids.append(mid)
    return model_ids
