"""Tests for Phase 8: OpenAI-compatible multi-backend hot-switching and per-model parameter profiles."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Literal, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import httpx
from discord import app_commands
from discord.ext import commands
from google.genai import types

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core.llm_profiles as llm_profiles
from cogs.assistant_cog import AssistantCog
from cogs.setup_cog import SetupCog, SetupPanelView, run_environment_health_check
from cogs.slash_cog import SlashCog
from core.access_control import GuardedCommandTree
from core.config import (
    RUNTIME_CONFIG_ALLOWED_KEYS,
    BotSettings,
    apply_runtime_overrides,
    load_settings,
    use_runtime_settings,
)
from core.llm_client import (
    generate_with_fallback,
    get_active_model_cooldowns,
    reset_model_cooldowns,
)
from core.openai_adapter import (
    OpenAICompatHTTPError,
    build_openai_payload,
    convert_gemini_contents_to_openai_messages,
    generate_openai_compat,
    list_openai_models,
    python_callable_to_openai_tool,
    strip_think_blocks,
)
from core.owner_views import OwnerOnlyDetailView
from engines import assistant_db


def _make_settings(**overrides) -> BotSettings:
    defaults = dict(
        env_file=".env.test_missing",
        bot_instance_name="OpenAITestBot",
        discord_bot_token="tok",
        gemini_api_key="gem_secret_123456",
        target_channel_id=1001,
        enable_japanese_mode=False,
        enable_flashcard_mode=False,
        enable_game_wiki=False,
        enable_board_games=False,
        enable_voice_tts=False,
        bot_owner_ids=(9000,),
        openai_base_url="http://127.0.0.1:8080/v1",
        openai_api_key="oa_secret_987654",
        openai_default_model="qwen4-35b",
        llm_profiles_file="data/llm_profiles.example.json",
    )
    defaults.update(overrides)
    return BotSettings(**defaults)


class _IsolatedDbMixin:
    def _setup_isolated_db(self, db_name: str = "test_openai_profiles.db"):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_dir = assistant_db.DB_DIR
        self.orig_data_dir = assistant_db.DATA_DIR
        tmp_path = Path(self.tmpdir.name)
        assistant_db.DB_DIR = tmp_path
        assistant_db.DATA_DIR = tmp_path
        assistant_db._initialized_dbs.clear()
        llm_profiles._initialized_profile_dbs.clear()
        llm_profiles.set_active_settings(None)
        reset_model_cooldowns()
        self.env_patch = patch.dict(os.environ, {"DB_NAME": db_name})
        self.env_patch.start()
        assistant_db.init_db()
        llm_profiles.init_llm_profile_tables()

    def _teardown_isolated_db(self):
        reset_model_cooldowns()
        llm_profiles.set_active_settings(None)
        self.env_patch.stop()
        assistant_db._initialized_dbs.clear()
        llm_profiles._initialized_profile_dbs.clear()
        assistant_db.DB_DIR = self.orig_db_dir
        assistant_db.DATA_DIR = self.orig_data_dir
        self.tmpdir.cleanup()


class TestConfigAndProfileStorage(unittest.TestCase, _IsolatedDbMixin):
    def setUp(self):
        self._setup_isolated_db("test_profiles_storage.db")

    def tearDown(self):
        self._teardown_isolated_db()

    def test_openai_only_startup_config_and_secret_guards(self):
        self.assertNotIn("gemini_api_key", RUNTIME_CONFIG_ALLOWED_KEYS)
        self.assertNotIn("openai_api_key", RUNTIME_CONFIG_ALLOWED_KEYS)
        self.assertIn("openai_base_url", RUNTIME_CONFIG_ALLOWED_KEYS)
        self.assertIn("openai_default_model", RUNTIME_CONFIG_ALLOWED_KEYS)
        self.assertIn("llm_profiles_file", RUNTIME_CONFIG_ALLOWED_KEYS)

        # Neither Gemini nor OpenAI -> raises ValueError
        with patch.dict(
            os.environ,
            {"DISCORD_BOT_TOKEN": "tok", "TARGET_CHANNEL_ID": "123"},
            clear=True,
        ):
            with self.assertRaises(ValueError):
                load_settings()

        # OpenAI-only without GEMINI_API_KEY succeeds and defaults primary_model to openai-default
        with patch.dict(
            os.environ,
            {
                "DISCORD_BOT_TOKEN": "tok",
                "TARGET_CHANNEL_ID": "123",
                "OPENAI_BASE_URL": "http://127.0.0.1:8080/v1/",
                "OPENAI_MODEL": "qwen4-35b",
            },
            clear=True,
        ):
            s = load_settings()
            self.assertEqual(s.gemini_api_key, "")
            self.assertEqual(s.openai_base_url, "http://127.0.0.1:8080/v1")
            self.assertEqual(s.openai_default_model, "qwen4-35b")
            self.assertEqual(s.primary_model, "openai-default")
            self.assertEqual(s.fallback_models, [])
            self.assertEqual(s.final_fallback_model, "")

        # Runtime override ignores secrets and validates openai_base_url
        s2 = _make_settings()
        applied = apply_runtime_overrides(
            s2,
            {
                "openai_api_key": "hacked",
                "gemini_api_key": "hacked",
                "openai_base_url": "ftp://evil.local/v1",
                "openai_default_model": "qwen3-8b",
            },
        )
        self.assertEqual(applied, ["openai_default_model"])
        self.assertEqual(s2.openai_api_key, "oa_secret_987654")
        self.assertEqual(s2.gemini_api_key, "gem_secret_123456")
        self.assertEqual(s2.openai_base_url, "http://127.0.0.1:8080/v1")
        self.assertEqual(s2.openai_default_model, "qwen3-8b")

    def test_profile_validation_secret_rejection_clamping_and_merge_precedence(self):
        # Reject raw api_key in dict or SQLite upsert
        with self.assertRaises(ValueError):
            llm_profiles.upsert_db_profile(
                {
                    "profile_id": "bad-prof",
                    "backend": "openai_compat",
                    "model": "qwen4-35b",
                    "base_url": "http://127.0.0.1:8080/v1",
                    "api_key": "sk-raw-secret-forbidden",
                }
            )

        # Reject invalid base_url and raw key in api_key_env
        with self.assertRaises(ValueError):
            llm_profiles.validate_base_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            llm_profiles.validate_and_normalize_profile_dict(
                {
                    "profile_id": "bad-env",
                    "backend": "openai_compat",
                    "model": "qwen4-35b",
                    "api_key_env": "sk-not-an-env-var",
                }
            )

        # Numeric clamping & SQLite CRUD + LAN IP allowed
        saved = llm_profiles.upsert_db_profile(
            {
                "profile_id": "qwen4-35b",
                "backend": "openai_compat",
                "model": "qwen4-35b-instruct",
                "base_url": "http://192.168.1.50:8080/v1/",
                "api_key_env": "MY_LOCAL_KEY",
                "temperature": 9.9,
                "top_p": -1.0,
                "max_tokens": 999999,
                "timeout": 9999,
                "reasoning_effort": "high",
                "extra_body": {"min_p": 0.05},
            }
        )
        self.assertEqual(saved.base_url, "http://192.168.1.50:8080/v1")
        self.assertEqual(saved.temperature, 2.0)
        self.assertEqual(saved.top_p, 0.0)
        self.assertEqual(saved.max_tokens, 200000)
        self.assertEqual(saved.timeout, 600.0)
        self.assertEqual(saved.extra_body, {"min_p": 0.05})

        # JSON + DB + Env merge: DB overrides JSON example for qwen4-35b, JSON provides qwen3-8b, Env provides openai-default
        json_path = Path(self.tmpdir.name) / "custom_profiles.json"
        json_path.write_text(
            json.dumps(
                {
                    "profiles": {
                        "qwen4-35b": {
                            "backend": "openai_compat",
                            "model": "qwen4-from-json",
                            "base_url": "http://127.0.0.1:9000/v1",
                        },
                        "inkling-2-mini": {
                            "backend": "openai_compat",
                            "model": "inkling-2-mini",
                            "temperature": 0.35,
                            "supports_vision": False,
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        s = _make_settings(llm_profiles_file=str(json_path))
        all_p = llm_profiles.load_all_profiles(s)
        self.assertIn("openai-default", all_p)
        self.assertEqual(all_p["qwen4-35b"].model, "qwen4-35b-instruct")  # DB overrides JSON
        self.assertEqual(all_p["inkling-2-mini"].base_url, "http://127.0.0.1:8080/v1")  # inherited
        self.assertFalse(all_p["inkling-2-mini"].supports_vision)

        # openai:<model> syntax & Gemini fallback resolution
        inline_prof = llm_profiles.resolve_model_profile("openai:deepseek-r1", settings=s)
        self.assertEqual(inline_prof.backend, "openai_compat")
        self.assertEqual(inline_prof.model, "deepseek-r1")
        self.assertEqual(inline_prof.base_url, "http://127.0.0.1:8080/v1")

        gem_prof = llm_profiles.resolve_model_profile("gemini-flash-lite-latest", settings=s)
        self.assertEqual(gem_prof.backend, "gemini")
        self.assertTrue(gem_prof.supports_audio)

        self.assertTrue(llm_profiles.delete_db_profile("qwen4-35b"))
        self.assertIsNone(llm_profiles.get_db_profile("qwen4-35b"))

        # Secret redaction
        with patch.dict(os.environ, {"MY_LOCAL_KEY": "secret_local_token_xyz"}):
            redacted = llm_profiles.redact_llm_secrets(
                "Error Bearer secret_local_token_xyz key=oa_secret_987654 gem=gem_secret_123456",
                s,
            )
            self.assertNotIn("secret_local_token_xyz", redacted)
            self.assertNotIn("oa_secret_987654", redacted)
            self.assertNotIn("gem_secret_123456", redacted)


class TestOpenAIAdapterAndHybridFallback(unittest.IsolatedAsyncioTestCase, _IsolatedDbMixin):
    def setUp(self):
        self._setup_isolated_db("test_openai_adapter.db")

    def tearDown(self):
        self._teardown_isolated_db()

    def test_message_tool_think_and_json_mode_translation(self):
        # 1. Strip think blocks
        self.assertEqual(
            strip_think_blocks("<think>internal reasoning\nstep 2</think>\n最終答案！"),
            "最終答案！",
        )

        # 2. Contents translation: list[Part] (shadowing style) and Content with image bytes
        part_list = [
            types.Part.from_text(text="請描述這張圖"),
            types.Part.from_bytes(data=b"\x89PNG", mime_type="image/png"),
        ]
        msgs_parts = convert_gemini_contents_to_openai_messages(
            part_list,
            system_instruction="你是助手",
            system_role="developer",
        )
        self.assertEqual(msgs_parts[0], {"role": "developer", "content": "你是助手"})
        self.assertEqual(msgs_parts[1]["role"], "user")
        self.assertIsInstance(msgs_parts[1]["content"], list)
        self.assertEqual(msgs_parts[1]["content"][1]["type"], "image_url")
        self.assertTrue(msgs_parts[1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))

        msgs_conv = convert_gemini_contents_to_openai_messages(
            [
                types.Content(role="user", parts=[types.Part.from_text(text="你好")]),
                types.Content(role="model", parts=[types.Part.from_text(text="嗨！")]),
                types.Content(role="user", parts=[types.Part.from_text(text="繼續")]),
            ]
        )
        self.assertEqual([m["role"] for m in msgs_conv], ["user", "assistant", "user"])

        # 3. Python callable to OpenAI tool schema
        def sample_tool(
            query: str,
            limit: int = 5,
            tags: Optional[list[str]] = None,
            mode: Literal["fast", "full"] = "fast",
        ) -> str:
            """Search items.

            Args:
                query: Search query text.
                limit: Max items.
            """
            return query

        schema = python_callable_to_openai_tool(sample_tool)
        fn_obj = schema["function"]
        self.assertEqual(fn_obj["name"], "sample_tool")
        self.assertEqual(fn_obj["parameters"]["required"], ["query"])
        self.assertEqual(fn_obj["parameters"]["properties"]["query"]["type"], "string")
        self.assertEqual(fn_obj["parameters"]["properties"]["limit"]["type"], "integer")
        self.assertEqual(fn_obj["parameters"]["properties"]["tags"]["type"], "array")
        self.assertEqual(fn_obj["parameters"]["properties"]["mode"]["enum"], ["fast", "full"])

        # 4. Payload merge & JSON object vs array safety
        prof = llm_profiles.ModelProfile(
            profile_id="qwen4-35b",
            label="Qwen4",
            backend="openai_compat",
            model="qwen4-35b",
            base_url="http://127.0.0.1:8080/v1",
            temperature=0.65,
            top_p=0.9,
            max_tokens=2048,
            presence_penalty=0.15,
            reasoning_effort="medium",
            extra_body={"chat_template_kwargs": {"enable_thinking": True}},
        )
        cfg_obj = types.GenerateContentConfig(temperature=0.1, response_mime_type="application/json")
        payload_obj = build_openai_payload(prof, [{"role": "user", "content": "回傳 JSON 物件"}], cfg_obj)
        self.assertEqual(payload_obj["temperature"], 0.65)
        self.assertEqual(payload_obj["max_tokens"], 2048)
        self.assertEqual(payload_obj["reasoning_effort"], "medium")
        self.assertEqual(payload_obj["response_format"], {"type": "json_object"})
        self.assertEqual(payload_obj["chat_template_kwargs"], {"enable_thinking": True})

        # Array schema must NOT force json_object
        cfg_arr = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
        )
        payload_arr = build_openai_payload(prof, [{"role": "user", "content": "list items"}], cfg_arr)
        self.assertNotIn("response_format", payload_arr)

        # Array prompt must NOT force json_object
        payload_arr_prompt = build_openai_payload(
            prof,
            [{"role": "user", "content": "請嚴格以 JSON 陣列格式輸出：\n[\n  {\"front\": \"a\"}\n]"}],
            cfg_obj,
        )
        self.assertNotIn("response_format", payload_arr_prompt)

    async def test_openai_tool_loop_and_http_error_mapping(self):
        prof = llm_profiles.ModelProfile(
            profile_id="qwen4-35b",
            label="Qwen4",
            backend="openai_compat",
            model="qwen4-35b",
            base_url="http://127.0.0.1:8080/v1",
            api_key_env="OPENAI_API_KEY",
            strip_think_tags=True,
        )
        tool_calls_log: list[str] = []

        def lookup_score(name: str) -> str:
            """Lookup score."""
            tool_calls_log.append(name)
            return f"{name}: 99"

        fake_responses = [
            SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "lookup_score",
                                            "arguments": '{"name": "Alice"}',
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                },
            ),
            SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": "<think>Alice got 99</think>\nAlice 的分數是 99 分！",
                            },
                        }
                    ],
                },
            ),
        ]

        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=fake_responses)
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=False)

        with patch("core.openai_adapter.httpx.AsyncClient", return_value=mock_cm):
            resp = await generate_openai_compat(
                prof,
                "查詢 Alice 分數",
                types.GenerateContentConfig(tools=[lookup_score]),
                settings=_make_settings(),
            )
        self.assertEqual(tool_calls_log, ["Alice"])
        self.assertEqual(resp.text, "Alice 的分數是 99 分！")
        self.assertEqual(resp.usage_metadata.total_token_count, 43)

        # HTTP 429 redacts API key
        err_resp = SimpleNamespace(
            status_code=429,
            headers={"Retry-After": "12"},
            text="rate limit oa_secret_987654",
            json=lambda: {"error": {"message": "Rate limit exceeded for key oa_secret_987654"}},
        )
        mock_client_err = MagicMock()
        mock_client_err.post = AsyncMock(return_value=err_resp)
        mock_cm_err = MagicMock()
        mock_cm_err.__aenter__ = AsyncMock(return_value=mock_client_err)
        mock_cm_err.__aexit__ = AsyncMock(return_value=False)
        with patch("core.openai_adapter.httpx.AsyncClient", return_value=mock_cm_err):
            with self.assertRaises(OpenAICompatHTTPError) as ctx_err:
                await generate_openai_compat(
                    prof,
                    "hi",
                    types.GenerateContentConfig(),
                    settings=_make_settings(),
                )
        self.assertEqual(ctx_err.exception.status_code, 429)
        self.assertEqual(ctx_err.exception.retry_after, 12.0)
        self.assertNotIn("oa_secret_987654", str(ctx_err.exception))

        # list_openai_models
        models_resp = SimpleNamespace(
            status_code=200,
            json=lambda: {"data": [{"id": "qwen4-35b"}, {"id": "qwen3-8b"}]},
        )
        mock_client_m = MagicMock()
        mock_client_m.get = AsyncMock(return_value=models_resp)
        mock_cm_m = MagicMock()
        mock_cm_m.__aenter__ = AsyncMock(return_value=mock_client_m)
        mock_cm_m.__aexit__ = AsyncMock(return_value=False)
        with patch("core.openai_adapter.httpx.AsyncClient", return_value=mock_cm_m):
            m_list = await list_openai_models("http://127.0.0.1:8080/v1")
        self.assertEqual(m_list, ["qwen4-35b", "qwen3-8b"])

    async def test_hybrid_fallback_audio_skip_429_and_tool_ledger_handoff(self):
        settings = _make_settings(
            primary_model="qwen4-35b",
            fallback_models=["gemini-flash-lite-latest"],
            final_fallback_model="gemini-flash-lite-latest",
        )
        llm_profiles.set_active_settings(settings)
        llm_profiles.upsert_db_profile(
            {
                "profile_id": "qwen4-35b",
                "backend": "openai_compat",
                "model": "qwen4-35b",
                "base_url": "http://127.0.0.1:8080/v1",
                "supports_vision": True,
                "supports_audio": False,
                "supports_video": False,
            }
        )

        # 1. Audio payload skips OpenAI-compat and calls Gemini directly (even without passing `settings`!)
        gemini_calls: list[dict] = []

        async def _fake_gemini_gen(*, model, contents, config):
            gemini_calls.append({"model": model, "contents": contents, "config": config})
            return SimpleNamespace(text="音訊由 Gemini 處理完成")

        fake_gemini = SimpleNamespace(
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=AsyncMock(side_effect=_fake_gemini_gen)))
        )

        audio_contents = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_text(text="聽聽看"),
                    types.Part.from_bytes(data=b"OggS", mime_type="audio/ogg"),
                ],
            )
        ]
        with patch("core.llm_client.generate_openai_compat", new=AsyncMock()) as mock_oa:
            resp_audio, used_audio = await generate_with_fallback(
                client=fake_gemini,
                models_to_try=settings.models_to_try,
                contents=audio_contents,
                config=types.GenerateContentConfig(),
                context_label="音訊測試",
            )
        mock_oa.assert_not_awaited()
        self.assertEqual(used_audio, "gemini-flash-lite-latest")
        self.assertIn("Gemini", resp_audio.text)

        # 2. Side-effect tool executed on OpenAI-compat, then OpenAI fails with 429 -> Gemini gets handoff without tools!
        reset_model_cooldowns()
        gemini_calls.clear()
        side_effect_runs: list[str] = []

        def create_todo_side_effect(item: str) -> str:
            """Create todo."""
            side_effect_runs.append(item)
            return f"已新增待辦：{item}"

        async def _oa_runs_tool_then_429(profile, contents, config, **kwargs):
            # Simulate tool running inside OpenAI loop before rate limit on round 2
            await generate_openai_compat_tool_sim(config.tools[0], "買牛奶")
            raise OpenAICompatHTTPError(429, "rate limit")

        async def generate_openai_compat_tool_sim(fn, val):
            fn(item=val)

        with patch("core.llm_client.generate_openai_compat", new=AsyncMock(side_effect=_oa_runs_tool_then_429)):
            with use_runtime_settings(settings):
                resp_fb, used_fb = await generate_with_fallback(
                    client=fake_gemini,
                    models_to_try=["qwen4-35b", "gemini-flash-lite-latest"],
                    contents=[types.Content(role="user", parts=[types.Part.from_text(text="幫我記買牛奶")])],
                    config=types.GenerateContentConfig(tools=[create_todo_side_effect]),
                    context_label="混合交接",
                )
        self.assertEqual(used_fb, "gemini-flash-lite-latest")
        self.assertEqual(side_effect_runs, ["買牛奶"])
        self.assertIn("qwen4-35b", get_active_model_cooldowns())
        self.assertIsNone(gemini_calls[-1]["config"].tools)
        self.assertIn("已新增待辦：買牛奶", gemini_calls[-1]["contents"][-1].parts[-1].text)

        # 3. OpenAI-only mode (client=None) succeeds directly via OpenAI-compat
        reset_model_cooldowns()
        with patch(
            "core.llm_client.generate_openai_compat",
            new=AsyncMock(return_value=SimpleNamespace(text="純本地模型回覆", usage_metadata=None, candidates=[])),
        ):
            resp_local, used_local = await generate_with_fallback(
                client=None,
                models_to_try=["gemini-flash-lite-latest", "qwen4-35b"],
                contents="你好",
                config=types.GenerateContentConfig(),
                settings=settings,
            )
        self.assertEqual(used_local, "qwen4-35b")
        self.assertEqual(resp_local.text, "純本地模型回覆")


class TestCommandsSetupAndSlashIntegration(unittest.IsolatedAsyncioTestCase, _IsolatedDbMixin):
    def setUp(self):
        self._setup_isolated_db("test_openai_ui_cmds.db")

    def tearDown(self):
        self._teardown_isolated_db()

    @staticmethod
    def _make_guild_ctx(user_id: int = 9000, content: str = "!models"):
        ch = SimpleNamespace(id=1001, name="general", mention="<#1001>", guild=None)
        guild = MagicMock()
        guild.id = 500
        guild.name = "TestGuild"
        guild.me = SimpleNamespace(guild_permissions=SimpleNamespace(connect=True, speak=True))
        guild.voice_channels = []
        ch.guild = guild
        ctx = MagicMock()
        ctx.author = SimpleNamespace(
            id=user_id,
            display_name=f"User{user_id}",
            guild_permissions=SimpleNamespace(administrator=True, manage_guild=True),
        )
        ctx.guild = guild
        ctx.channel = ch
        ctx.message = SimpleNamespace(author=ctx.author, guild=guild, channel=ch, content=content, attachments=[], mentions=[])
        ctx.send = AsyncMock(return_value=MagicMock())
        return ctx

    async def test_models_use_and_profile_commands_preserve_guild_privacy(self):
        settings = _make_settings()
        llm_profiles.set_active_settings(settings)
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.none(), help_command=None)
        bot.is_owner = AsyncMock(return_value=False)
        cog = AssistantCog(bot, settings, MagicMock(), gemini_client=None)
        try:
            # 1. !models profile add
            ctx_add = self._make_guild_ctx(9000, "!models profile add qwen4-35b Qwen4 http://127.0.0.1:8080/v1 temperature=0.6")
            await cog._handle_models_command(ctx_add)
            pub_text = ctx_add.send.call_args.kwargs.get("content", "")
            self.assertNotIn("http://", pub_text)
            self.assertNotIn("qwen4", pub_text.lower())
            self.assertIsInstance(ctx_add.send.call_args.kwargs["view"], OwnerOnlyDetailView)
            prof = llm_profiles.get_db_profile("qwen4-35b")
            self.assertIsNotNone(prof)
            self.assertEqual(prof.temperature, 0.6)

            # 2. !models use qwen4-35b
            ctx_use = self._make_guild_ctx(9000, "!models use qwen4-35b")
            await cog._handle_models_command(ctx_use)
            self.assertEqual(settings.primary_model, "qwen4-35b")
            self.assertEqual(assistant_db.get_runtime_config_overrides()["primary_model"], "qwen4-35b")
            pub_use = ctx_use.send.call_args.kwargs.get("content", "")
            self.assertNotIn("qwen4", pub_use.lower())
            self.assertNotIn("127.0.0.1", pub_use)

            # 3. !models profile list & del
            ctx_list = self._make_guild_ctx(9000)
            await cog._handle_models_command(ctx_list, action="profile", arg="list")
            self.assertIsInstance(ctx_list.send.call_args.kwargs["view"], OwnerOnlyDetailView)

            ctx_del = self._make_guild_ctx(9000)
            await cog._handle_models_command(ctx_del, action="profile", arg="del qwen4-35b")
            self.assertIsNone(llm_profiles.get_db_profile("qwen4-35b"))
        finally:
            await bot.close()

    async def test_setup_panel_and_health_check_with_openai_compat(self):
        settings = _make_settings(primary_model="qwen4-35b")
        llm_profiles.set_active_settings(settings)
        llm_profiles.upsert_db_profile(
            {
                "profile_id": "qwen4-35b",
                "backend": "openai_compat",
                "model": "qwen4-35b",
                "base_url": "http://127.0.0.1:8080/v1",
            }
        )
        bot = MagicMock()
        bot.is_owner = AsyncMock(return_value=False)
        ch = SimpleNamespace(
            id=1001,
            name="general",
            permissions_for=lambda _m: SimpleNamespace(
                send_messages=True,
                embed_links=True,
                attach_files=True,
                read_message_history=True,
                create_public_threads=True,
            ),
        )
        bot.get_channel.side_effect = lambda cid: ch if cid == 1001 else None
        cog = SetupCog(bot, settings, MagicMock(), gemini_client=None)

        view = SetupPanelView(cog, active_tab="models")
        first_select = [c for c in view.children if isinstance(c, discord.ui.Select)][0]
        self.assertLessEqual(len(first_select.options), 25)
        opt_vals = [o.value for o in first_select.options]
        self.assertIn("qwen4-35b", opt_vals)

        # Health check runs OpenAI-compat check and redacts secrets on error
        with (
            patch("cogs.setup_cog.shutil.which", return_value="ffmpeg"),
            patch("cogs.setup_cog.list_openai_models", new=AsyncMock(side_effect=RuntimeError("bad key oa_secret_987654"))),
        ):
            results = await run_environment_health_check(
                bot,
                settings,
                gemini_client=None,
                guild=SimpleNamespace(me=SimpleNamespace(guild_permissions=SimpleNamespace()), voice_channels=[]),
                channel=ch,
                include_api_ping=True,
            )
        by_name = {r["name"]: r for r in results}
        self.assertIn("OpenAI 相容端點連線", by_name)
        self.assertFalse(by_name["OpenAI 相容端點連線"]["ok"])
        self.assertNotIn("oa_secret_987654", by_name["OpenAI 相容端點連線"]["detail"])

    async def test_slash_admin_model_use_autocomplete_and_profile(self):
        settings = _make_settings()
        llm_profiles.set_active_settings(settings)
        llm_profiles.upsert_db_profile(
            {
                "profile_id": "qwen4-35b",
                "backend": "openai_compat",
                "model": "qwen4-35b",
                "base_url": "http://127.0.0.1:8080/v1",
            }
        )
        bot = commands.Bot(
            command_prefix="!",
            intents=discord.Intents.none(),
            help_command=None,
            tree_cls=GuardedCommandTree,
        )
        bot.settings = settings
        lg = MagicMock()
        try:
            with patch.object(AssistantCog, "cog_load", new=AsyncMock()):
                asst_cog = AssistantCog(bot, settings, lg, gemini_client=None)
                slash_cog = SlashCog(bot, settings, lg)
                await bot.add_cog(asst_cog)
                await bot.add_cog(slash_cog)

            # Non-owner gets empty autocomplete
            non_owner_inter = MagicMock(spec=discord.Interaction)
            non_owner_inter.user = SimpleNamespace(id=111)
            self.assertEqual(
                await slash_cog.admin_model_use_autocomplete(non_owner_inter, "qwen"),
                [],
            )

            # Owner gets qwen4-35b choice
            owner_inter = MagicMock(spec=discord.Interaction)
            owner_inter.user = SimpleNamespace(id=9000, display_name="Owner", guild_permissions=None)
            owner_inter.guild_id = 500
            owner_inter.guild = SimpleNamespace(id=500, name="TestGuild")
            owner_inter.channel = SimpleNamespace(id=1001, name="general")
            owner_inter.response = MagicMock()
            owner_inter.response.is_done = MagicMock(return_value=False)
            owner_inter.response.defer = AsyncMock()
            owner_inter.followup = MagicMock()
            owner_inter.followup.send = AsyncMock(return_value=MagicMock())

            choices = await slash_cog.admin_model_use_autocomplete(owner_inter, "qwen4")
            self.assertTrue(any(c.value == "qwen4-35b" for c in choices))
            self.assertIsInstance(choices[0], app_commands.Choice)

            await slash_cog.admin_model_use.callback(slash_cog, owner_inter, model="qwen4-35b")
            self.assertEqual(settings.primary_model, "qwen4-35b")

            # /admin model_profile add
            owner_inter.response.is_done = MagicMock(return_value=False)
            owner_inter.response.defer.reset_mock()
            owner_inter.followup.send.reset_mock()
            await slash_cog.admin_model_profile.callback(
                slash_cog,
                owner_inter,
                action="add",
                profile_id="slash-local",
                model="gemma-4-12b-it",
                base_url="http://127.0.0.1:1234/v1",
                temperature=0.3,
                reasoning_effort="low",
                strip_think_tags=True,
            )
            created = llm_profiles.get_db_profile("slash-local")
            self.assertIsNotNone(created)
            self.assertEqual(created.model, "gemma-4-12b-it")
            self.assertEqual(created.temperature, 0.3)
            self.assertEqual(created.reasoning_effort, "low")
        finally:
            await bot.close()

    async def test_setup_model_select_local_sets_flash_lite_first_fallback_and_excludes_local_fallbacks(self):
        from cogs.setup_cog import SetupPanelView
        from core.config import DEFAULT_FINAL_FALLBACK_MODEL, DEFAULT_PRIMARY_MODEL

        settings = _make_settings(
            gemini_api_key="AIzaFakeKey",
            primary_model="gemini-flash-lite-latest",
            fallback_models=["qwen4-35b-a3b", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"],
            final_fallback_model="gemini-flash-lite-latest",
        )
        llm_profiles.set_active_settings(settings)
        llm_profiles.upsert_db_profile(
            {
                "profile_id": "qwen4-35b-a3b",
                "backend": "openai_compat",
                "model": "qwen4-35b-a3b-q8_0",
                "base_url": "http://127.0.0.1:18080/v1",
                "supports_vision": True,
                "supports_tools": True,
            }
        )
        llm_profiles.upsert_db_profile(
            {
                "profile_id": "muse-glimmer-1.5-30b",
                "backend": "openai_compat",
                "model": "muse-glimmer-1.5-30b-int4",
                "base_url": "http://127.0.0.1:18080/v1",
                "supports_vision": False,
                "supports_tools": True,
            }
        )

        cog = SimpleNamespace(settings=settings, bot=SimpleNamespace(guilds=[]), logger=MagicMock())
        view = SetupPanelView.__new__(SetupPanelView)
        view.cog = cog
        view.health_results = "stale"
        view.status_note = ""
        view._rebuild_items = MagicMock()
        view.build_embed = MagicMock(return_value=discord.Embed(title="test"))

        interaction = MagicMock()
        interaction.response = MagicMock()
        interaction.response.edit_message = AsyncMock()

        # 1. Selecting a local openai_compat profile puts gemini-flash-lite-latest FIRST and excludes all local fallbacks
        select_local = SimpleNamespace(values=["qwen4-35b-a3b"])
        cb_local = view._make_model_select_callback(select_local)
        await cb_local(interaction)

        self.assertEqual(settings.primary_model, "qwen4-35b-a3b")
        self.assertEqual(settings.fallback_models[0], DEFAULT_PRIMARY_MODEL)
        self.assertEqual(settings.final_fallback_model, DEFAULT_FINAL_FALLBACK_MODEL)
        for fb in settings.fallback_models:
            self.assertNotEqual(
                llm_profiles.resolve_model_profile(fb, settings=settings).backend,
                "openai_compat",
                f"Local model {fb} must not appear in fallback_models",
            )
        self.assertIn(DEFAULT_PRIMARY_MODEL, view.status_note)

        # 2. Selecting a Gemini model keeps zero openai_compat models in fallback_models
        settings.fallback_models = ["muse-glimmer-1.5-30b", "gemini-3.5-flash-lite"]
        select_gemini = SimpleNamespace(values=[DEFAULT_PRIMARY_MODEL])
        cb_gemini = view._make_model_select_callback(select_gemini)
        await cb_gemini(interaction)

        self.assertEqual(settings.primary_model, DEFAULT_PRIMARY_MODEL)
        self.assertEqual(settings.fallback_models, ["gemini-3.5-flash-lite"])
        for fb in settings.fallback_models:
            self.assertNotEqual(
                llm_profiles.resolve_model_profile(fb, settings=settings).backend,
                "openai_compat",
            )


if __name__ == "__main__":
    unittest.main()
