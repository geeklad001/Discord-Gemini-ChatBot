"""Regression tests for Phase 3: Multi-channel policy, recurring reminders + buttons, and !stats telemetry."""

import logging
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from google.genai import types

import core.chat_pipeline as chat_pipeline
import engines.assistant_db as assistant_db
from cogs.assistant_cog import AssistantCog
from cogs.reminder_views import ReminderActionView
from core.config import BotSettings
from core.llm_client import generate_with_fallback, reset_model_cooldowns
from engines import assistant_tools


class TestPhase3ChannelsRemindersStats(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = assistant_db.DB_DIR
        self._orig_data = assistant_db.DATA_DIR
        assistant_db.DB_DIR = Path(self._tmp.name)
        assistant_db.DATA_DIR = Path(self._tmp.name)
        assistant_db._initialized_dbs.clear()
        assistant_db._blacklist_cache.clear()
        assistant_db._channel_config_cache.clear()
        assistant_db.init_db()
        reset_model_cooldowns()

    def tearDown(self) -> None:
        assistant_db.DB_DIR = self._orig_db
        assistant_db.DATA_DIR = self._orig_data
        assistant_db._initialized_dbs.clear()
        assistant_db._blacklist_cache.clear()
        assistant_db._channel_config_cache.clear()
        reset_model_cooldowns()
        self._tmp.cleanup()

    @staticmethod
    def _make_settings(**overrides) -> BotSettings:
        defaults = dict(
            env_file=".env.test",
            bot_instance_name="TestBot",
            discord_bot_token="tok",
            gemini_api_key="key",
            target_channel_id=1001,
            enable_japanese_mode=False,
            enable_game_wiki=True,
            enable_board_games=True,
            enable_flashcard_mode=True,
            bot_owner_ids=(999,),
        )
        defaults.update(overrides)
        return BotSettings(**defaults)

    async def test_channel_binding_thread_inheritance_and_feature_flags(self):
        settings = self._make_settings(extra_general_channel_ids=(2001,))
        ch_extra = SimpleNamespace(id=2001, parent_id=None)
        self.assertTrue(chat_pipeline.is_target_channel(ch_extra, settings))

        # Bind 3001 as rpg with wiki=0, memory=0, tools=0, auto_reply=False, style_note
        assistant_db.upsert_channel_config(
            3001,
            guild_id=500,
            mode="rpg",
            auto_reply=False,
            enable_wiki=0,
            enable_memory=0,
            enable_tools=0,
            style_note="保持精簡條列式",
        )
        ch_3001 = SimpleNamespace(id=3001, parent_id=None)
        policy = chat_pipeline.resolve_channel_policy(ch_3001, settings)
        self.assertTrue(policy["is_target"])
        self.assertEqual(policy["mode"], "rpg")
        self.assertFalse(policy["auto_reply"])
        self.assertFalse(policy["enable_wiki"])
        self.assertFalse(policy["enable_memory"])
        self.assertFalse(policy["enable_tools"])
        self.assertEqual(policy["style_note"], "保持精簡條列式")
        self.assertTrue(chat_pipeline.is_rpg_context(ch_3001, "hello"))

        # Thread under 3001 inherits policy
        th_3001 = SimpleNamespace(id=3099, parent_id=3001)
        th_policy = chat_pipeline.resolve_channel_policy(th_3001, settings)
        self.assertEqual(th_policy["mode"], "rpg")
        self.assertFalse(th_policy["enable_tools"])

        # Disabled channel blocks target routing
        assistant_db.upsert_channel_config(1001, guild_id=500, mode="disabled")
        self.assertFalse(chat_pipeline.is_target_channel(SimpleNamespace(id=1001, parent_id=None), settings))

        # Memory & Wiki flags suppress prompt injection & tools in prepare_and_generate_chat_response
        assistant_db.add_memory("共用記憶不該出現", scope="shared")
        msg = SimpleNamespace(
            id=1,
            channel=SimpleNamespace(id=3001, parent_id=None),
            author=SimpleNamespace(id=10, display_name="UserA"),
            clean_content="hello world",
            content="hello world",
            attachments=[],
            stickers=[],
            reference=None,
        )
        sys_txt = chat_pipeline.build_dynamic_system_instruction(
            settings,
            "general_prompt.txt",
            "BASE",
            message=msg,
        )
        self.assertNotIn("共用記憶不該出現", sys_txt)
        self.assertIn("保持精簡條列式", sys_txt)

        captured_tools = []

        async def _fake_gen(*, config, **_kwargs):
            captured_tools.append(config.tools)
            return SimpleNamespace(text="OK", usage_metadata=None), "m1"

        with patch("core.chat_pipeline.generate_with_fallback", side_effect=_fake_gen):
            await chat_pipeline.prepare_and_generate_chat_response(
                gemini_client=MagicMock(),
                settings=settings,
                message=msg,
                contents=[types.Content(role="user", parts=[types.Part.from_text(text="hi")])],
                system_prompt_fn=lambda *_a, **_kw: "SYS",
                base_temperature=0.5,
                context_label="測試",
            )
        self.assertEqual(captured_tools[0], [])

    async def test_channel_command_bind_flag_and_list(self):
        settings = self._make_settings()
        bot = MagicMock()
        bot.is_owner = AsyncMock(return_value=False)
        cog = AssistantCog(bot, settings, logging.getLogger("test"))

        owner_ctx = MagicMock()
        owner_ctx.interaction = None
        owner_ctx.author = SimpleNamespace(id=999, display_name="Owner", guild_permissions=None)
        owner_ctx.guild = SimpleNamespace(id=500)
        owner_ctx.channel = SimpleNamespace(id=1001)
        owner_ctx.send = AsyncMock()

        await cog.channel_command.callback(cog, owner_ctx, action="bind", arg="<#4001> japanese")
        cfg = assistant_db.get_channel_config(4001)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["mode"], "japanese")

        await cog.channel_command.callback(cog, owner_ctx, action="flag", arg="wiki off <#4001>")
        cfg = assistant_db.get_channel_config(4001)
        self.assertEqual(cfg["enable_wiki"], 0)

        await cog.channel_command.callback(cog, owner_ctx, action="list", arg=None)
        self.assertIn("embed", owner_ctx.send.call_args.kwargs)

        # Non-admin cannot mutate
        non_admin_ctx = MagicMock()
        non_admin_ctx.interaction = None
        non_admin_ctx.author = SimpleNamespace(
            id=123,
            display_name="Member",
            guild_permissions=SimpleNamespace(administrator=False, manage_guild=False),
        )
        non_admin_ctx.guild = SimpleNamespace(id=500)
        non_admin_ctx.channel = SimpleNamespace(id=1001)
        non_admin_ctx.send = AsyncMock()
        await cog.channel_command.callback(cog, non_admin_ctx, action="unbind", arg="<#4001>")
        self.assertIsNotNone(assistant_db.get_channel_config(4001))
        self.assertIn("僅限", non_admin_ctx.send.call_args.args[0])

    async def test_recurring_reminders_advancement_snooze_and_views(self):
        # Month-end clamping: Jan 31 -> Feb 28 (2025) / Feb 29 (2024 leap)
        jan31_2025 = datetime(2025, 1, 31, 9, 0, tzinfo=assistant_db.TZ_TAIPEI)
        nxt_2025 = assistant_db.compute_next_recurrence(jan31_2025, "monthly", now=jan31_2025)
        self.assertEqual((nxt_2025.year, nxt_2025.month, nxt_2025.day), (2025, 2, 28))

        jan31_2024 = datetime(2024, 1, 31, 9, 0, tzinfo=assistant_db.TZ_TAIPEI)
        nxt_2024 = assistant_db.compute_next_recurrence(jan31_2024, "monthly", now=jan31_2024)
        self.assertEqual((nxt_2024.year, nxt_2024.month, nxt_2024.day), (2024, 2, 29))

        past_iso = (datetime.now(assistant_db.TZ_TAIPEI) - timedelta(minutes=2)).isoformat()
        rid = assistant_db.add_reminder(1001, 10, "UserA", past_iso, "喝水", recurrence_rule="daily")
        due = assistant_db.get_pending_due_reminders()
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["recurrence_rule"], "daily")

        adv = assistant_db.advance_or_complete_reminder(rid)
        self.assertTrue(adv["updated"])
        self.assertTrue(adv["recurring"])
        self.assertEqual(len(assistant_db.get_pending_due_reminders()), 0)
        self.assertEqual(len(assistant_db.list_upcoming_reminders()), 1)

        # Snooze adds a separate one-shot reminder without disturbing recurring one
        snooze_id = assistant_db.snooze_reminder(rid, 15, user_id=10, channel_id=1001, user_name="UserA")
        self.assertIsNotNone(snooze_id)
        self.assertEqual(len(assistant_db.list_upcoming_reminders()), 2)

        # Community mode permission check on stop_recurring_reminder via view/db
        ok_deny, _ = assistant_db.stop_recurring_reminder(rid, user_id=777, enable_japanese_mode=False, is_admin=False)
        self.assertFalse(ok_deny)

        settings = self._make_settings()
        view = ReminderActionView(
            reminder_id=rid,
            owner_user_id=10,
            enable_japanese_mode=False,
            recurrence_rule="daily",
            settings=settings,
            bot=MagicMock(),
        )
        # Other non-admin user clicks Stop Recurring
        bad_inter = MagicMock()
        bad_inter.user = SimpleNamespace(
            id=777,
            display_name="Other",
            guild_permissions=SimpleNamespace(administrator=False, manage_guild=False),
        )
        bad_inter.response = MagicMock()
        bad_inter.response.send_message = AsyncMock()
        await view._stop_btn.callback(bad_inter)
        self.assertIn("僅限", bad_inter.response.send_message.call_args.args[0])

        # Owner clicks Stop Recurring
        ok_inter = MagicMock()
        ok_inter.user = SimpleNamespace(id=10, display_name="UserA", guild_permissions=None)
        ok_inter.message = MagicMock(embeds=[discord.Embed(description="喝水")])
        ok_inter.response = MagicMock()
        ok_inter.response.edit_message = AsyncMock()
        ok_inter.followup = MagicMock()
        ok_inter.followup.send = AsyncMock()
        await view._stop_btn.callback(ok_inter)
        ok_inter.response.edit_message.assert_awaited_once()
        # Only snooze one-shot remains active
        self.assertEqual(len(assistant_db.list_upcoming_reminders()), 1)

        # Reminder tool with recurrence
        tok = assistant_tools.current_discord_msg.set(
            SimpleNamespace(channel=SimpleNamespace(id=1001), author=SimpleNamespace(id=10, display_name="UserA"))
        )
        try:
            future_iso = (datetime.now(assistant_db.TZ_TAIPEI) + timedelta(hours=1)).isoformat()
            res = assistant_tools.set_reminder(future_iso, "開會", recurrence="weekly")
            self.assertIn("weekly", res)
        finally:
            assistant_tools.current_discord_msg.reset(tok)

    async def test_telemetry_recording_and_stats_command_owner_isolation(self):
        call_n = 0

        async def _fake_gen(*, model, **_kwargs):
            nonlocal call_n
            call_n += 1
            if call_n == 1:
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            usage = SimpleNamespace(prompt_token_count=100, candidates_token_count=50, total_token_count=150)
            return SimpleNamespace(text="成功回覆", usage_metadata=usage)

        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=_fake_gen)))
        cfg = types.GenerateContentConfig()
        resp, used = await generate_with_fallback(
            client=client,
            models_to_try=["m1", "m2"],
            contents=[types.Content(role="user", parts=[types.Part.from_text(text="hi")])],
            config=cfg,
            timeout=5.0,
            context_label="測試統計",
            use_cooldown=False,
        )
        self.assertEqual(used, "m2")
        self.assertEqual(resp.text, "成功回覆")

        assistant_db.record_wiki_miss("未知縮寫XYZ", source="auto_rag")
        assistant_db.record_wiki_miss("未知縮寫XYZ", source="wiki_cmd")

        summary = assistant_db.get_llm_telemetry_summary(days=7)
        self.assertEqual(summary["calls"], 2)
        self.assertEqual(summary["successes"], 1)
        self.assertEqual(summary["fallbacks"], 1)
        self.assertEqual(summary["err_429"], 1)
        self.assertEqual(summary["total_tokens"], 150)

        misses = assistant_db.get_wiki_miss_top(limit=5)
        self.assertEqual(len(misses), 1)
        self.assertEqual(misses[0]["miss_count"], 2)

        # !stats privacy & owner execution
        settings = self._make_settings()
        bot = MagicMock()
        bot.is_owner = AsyncMock(return_value=False)
        cog = AssistantCog(bot, settings, logging.getLogger("test"))

        non_owner_ctx = MagicMock()
        non_owner_ctx.interaction = None
        non_owner_ctx.author = SimpleNamespace(id=555, display_name="Guest")
        non_owner_ctx.channel = SimpleNamespace(id=1001)
        non_owner_ctx.guild = SimpleNamespace(id=500)
        non_owner_ctx.send = AsyncMock()
        await cog.stats_command.callback(cog, non_owner_ctx, arg=None)
        self.assertIn("僅限機器人擁有者", non_owner_ctx.send.call_args.args[0])

        owner_ctx = MagicMock()
        owner_ctx.interaction = None
        owner_ctx.author = SimpleNamespace(id=999, display_name="Owner")
        owner_ctx.channel = SimpleNamespace(id=1001)
        owner_ctx.guild = SimpleNamespace(id=500)
        owner_ctx.send = AsyncMock()
        await cog.stats_command.callback(cog, owner_ctx, arg=None)
        self.assertIn("view", owner_ctx.send.call_args.kwargs)  # owner-only button isolation in guild

        # Reset stats
        await cog.stats_command.callback(cog, owner_ctx, arg="reset")
        self.assertEqual(assistant_db.get_llm_telemetry_summary(days=7)["calls"], 0)
        self.assertEqual(assistant_db.get_wiki_miss_top(limit=5), [])


if __name__ == "__main__":
    unittest.main()
