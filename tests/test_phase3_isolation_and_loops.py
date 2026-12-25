"""Regression tests for Wave 3 isolation, loop fairness, reminder spam guard, and /card import inbox."""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import discord
from discord.ext import commands

from cogs.assistant.productivity_commands import AssistantProductivityMixin
from cogs.assistant_cog import AssistantCog
from cogs.flashcard_cog import FlashcardCog
from cogs.slash.flashcard_and_rpg import SlashFlashcardRpgMixin
from core.config import BotSettings
from engines import assistant_db, flashcard_engine, flashcard_learning


class _TempAssistantDbTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(
            os.environ,
            {
                "DB_NAME": "test_phase3.db",
                "ENABLE_JAPANESE_MODE": "false",
                "ENABLE_SAFETY_GUARDRAIL": "true",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        fixture = patch.multiple(
            assistant_db,
            DB_DIR=self.root,
            DATA_DIR=self.root,
            IMPORTS_DIR=self.root / "imports",
            MEDIA_DIR=self.root / "media",
        )
        fixture.start()
        self.addCleanup(fixture.stop)
        assistant_db._initialized_dbs.clear()
        with assistant_db._channel_config_lock:
            assistant_db._channel_config_cache.clear()
        assistant_db.init_db()
        self.addCleanup(self._clear_caches)

    def _clear_caches(self):
        assistant_db._initialized_dbs.clear()
        with assistant_db._channel_config_lock:
            assistant_db._channel_config_cache.clear()


def _make_settings(**overrides) -> BotSettings:
    defaults = dict(
        env_file=".env.community",
        bot_instance_name="Phase3TestBot",
        discord_bot_token="dummy",
        gemini_api_key="dummy",
        target_channel_id=1001,
        tts_channel_id=1002,
        general_channel_id=1003,
        enable_japanese_mode=True,
        enable_flashcard_mode=True,
        enable_game_wiki=False,
        enable_board_games=False,
        enable_voice_tts=False,
        enable_safety_guardrail=True,
        disable_safety_settings=True,
        tts_api_url="http://127.0.0.1:9880",
        bot_owner_ids=(9000,),
    )
    defaults.update(overrides)
    return BotSettings(**defaults)


def _make_user(uid: int, name: str, *, manage_messages: bool = False):
    return SimpleNamespace(
        id=uid,
        name=name,
        display_name=name,
        bot=False,
        guild_permissions=SimpleNamespace(
            administrator=False,
            manage_guild=False,
            manage_messages=manage_messages,
        ),
    )


def _make_ctx(user, guild_id: int, channel_id: int = 1001):
    guild = SimpleNamespace(id=guild_id, name=f"Guild-{guild_id}")
    channel = SimpleNamespace(id=channel_id, name="general", guild=guild)
    ctx = MagicMock()
    ctx.author = user
    ctx.guild = guild
    ctx.channel = channel
    ctx.send = AsyncMock(return_value=MagicMock())
    return ctx


class TestLearningPrepLoopNonStarvation(unittest.IsolatedAsyncioTestCase):
    def _make_cog(self):
        cog = FlashcardCog(
            bot=MagicMock(),
            gemini_client=MagicMock(),
            settings=_make_settings(enable_japanese_mode=True, enable_flashcard_mode=True),
            logger=MagicMock(),
        )
        return cog

    async def test_rotates_past_failing_and_served_channels(self):
        cog = self._make_cog()
        schedules = [
            {"channel_id": 10, "ai_enabled": True, "new_count": 1, "level": "N5", "topic": "生活"},
            {"channel_id": 20, "ai_enabled": True, "new_count": 1, "level": "N5", "topic": "生活"},
            {"channel_id": 30, "ai_enabled": True, "new_count": 1, "level": "N5", "topic": "生活"},
        ]
        served_channels: list[int] = []
        plan_calls: list[int] = []

        def fake_get_missing_plans(schedule, today):
            cid = int(schedule["channel_id"])
            plan_calls.append(cid)
            if cid == 10:
                raise RuntimeError("corrupt schedule row")
            return {
                "2026-12-25": [
                    {"front": f"詞{cid}", "level": "N5", "meaning": "測試", "category": "word"}
                ]
            }

        async def fake_generate_background(**kwargs):
            prompt = kwargs["contents"]
            if "詞20" in prompt:
                served_channels.append(20)
                return SimpleNamespace(text="[]"), "mock-model"
            if "詞30" in prompt:
                served_channels.append(30)
                return SimpleNamespace(text="[]"), "mock-model"
            raise AssertionError(f"Unexpected prompt: {prompt}")

        with (
            patch.object(flashcard_learning, "list_schedules", return_value=schedules),
            patch.object(flashcard_learning, "get_missing_plans", side_effect=fake_get_missing_plans),
            patch.object(flashcard_learning, "generation_seed", return_value=(10, [])),
            patch.object(flashcard_learning, "apply_example_response", return_value={}),
            patch.object(flashcard_learning, "store_plans", return_value=None),
            patch("core.video_qos.generate_background", side_effect=fake_generate_background),
        ):
            # Tick 1: channel 10 fails in get_missing_plans -> must continue to 20 and serve 20.
            await cog.learning_prep_loop.coro(cog)
            self.assertEqual(served_channels, [20])
            self.assertEqual(cog._prep_cursor_channel_id, 20)

            # Tick 2: must rotate past 20 and serve 30 (no starvation).
            await cog.learning_prep_loop.coro(cog)
            self.assertEqual(served_channels, [20, 30])
            self.assertEqual(cog._prep_cursor_channel_id, 30)

    async def test_ai_exception_advances_cursor_and_continues_to_next_channel(self):
        cog = self._make_cog()
        schedules = [
            {"channel_id": 100, "ai_enabled": True, "new_count": 1, "level": "N5", "topic": "生活"},
            {"channel_id": 200, "ai_enabled": True, "new_count": 1, "level": "N5", "topic": "生活"},
        ]
        served: list[int] = []

        def fake_get_missing_plans(schedule, today):
            cid = int(schedule["channel_id"])
            return {
                "2026-12-25": [
                    {"front": f"單字{cid}", "level": "N5", "meaning": "測試", "category": "word"}
                ]
            }

        async def fake_generate_background(**kwargs):
            if "單字100" in kwargs["contents"]:
                raise RuntimeError("JSON parse failure")
            served.append(200)
            return SimpleNamespace(text="[]"), "mock-model"

        with (
            patch.object(flashcard_learning, "list_schedules", return_value=schedules),
            patch.object(flashcard_learning, "get_missing_plans", side_effect=fake_get_missing_plans),
            patch.object(flashcard_learning, "generation_seed", return_value=(10, [])),
            patch.object(flashcard_learning, "apply_example_response", return_value={}),
            patch.object(flashcard_learning, "store_plans", return_value=None),
            patch("core.video_qos.generate_background", side_effect=fake_generate_background),
        ):
            await cog.learning_prep_loop.coro(cog)
            self.assertEqual(served, [200])
            self.assertEqual(cog._prep_cursor_channel_id, 200)


class TestReminderSpamGuard(_TempAssistantDbTestCase):
    def setUp(self):
        super().setUp()
        self.cog = AssistantProductivityMixin()
        self.cog.logger = Mock()
        self.cog.settings = _make_settings(enable_japanese_mode=False)
        self.cog.bot = SimpleNamespace(get_channel=Mock(return_value=None), fetch_channel=AsyncMock())
        self.cog._reminder_fail_counts = {}
        self.due = (datetime.now(assistant_db.TZ_TAIPEI) - timedelta(minutes=1)).isoformat()

    async def test_no_resend_when_advance_fails_after_channel_send(self):
        rid = assistant_db.add_reminder(77, 1, "Alice", self.due, "drink water")
        channel = SimpleNamespace(id=77, send=AsyncMock(return_value=MagicMock()))
        self.cog.bot.get_channel.return_value = channel

        with patch.object(
            assistant_db,
            "advance_or_complete_reminder",
            side_effect=[RuntimeError("transient db lock"), {"updated": True}],
        ) as adv_mock:
            await self.cog._run_reminder_check_loop()
            await self.cog._run_reminder_check_loop()

        # Discord channel must only receive the reminder ONCE even though DB advance failed on tick 1.
        channel.send.assert_awaited_once()
        self.assertEqual(adv_mock.call_count, 2)
        adv_mock.assert_called_with(rid)
        self.assertIn((rid, self.due), self.cog._delivered_reminder_guard)

    async def test_mark_reminder_failed_error_does_not_abort_remaining_reminders(self):
        rid_bad = assistant_db.add_reminder(101, 1, "Alice", self.due, "forbidden reminder")
        rid_good = assistant_db.add_reminder(202, 2, "Bob", self.due, "good reminder")

        err_403 = RuntimeError("forbidden")
        err_403.status = 403
        good_channel = SimpleNamespace(id=202, send=AsyncMock(return_value=MagicMock()))

        def fake_get_channel(cid):
            return good_channel if cid == 202 else None

        self.cog.bot.get_channel.side_effect = fake_get_channel
        self.cog.bot.fetch_channel.side_effect = err_403

        with patch(
            "cogs.assistant.productivity_commands.mark_reminder_failed",
            side_effect=RuntimeError("db write error"),
        ) as fail_mock:
            await self.cog._run_reminder_check_loop()

        fail_mock.assert_called_once_with(rid_bad, self.due)
        good_channel.send.assert_awaited_once()
        with assistant_db.get_conn() as conn:
            row_good = conn.execute("SELECT is_sent FROM reminders WHERE id = ?", (rid_good,)).fetchone()
        self.assertEqual(row_good["is_sent"], 1)


class TestChannelConfigsCrossGuildIsolation(_TempAssistantDbTestCase):
    def test_list_channel_configs_isolates_guilds_and_zero(self):
        assistant_db.upsert_channel_config(10, guild_id=0, mode="general")
        assistant_db.upsert_channel_config(1001, guild_id=100, mode="general")
        assistant_db.upsert_channel_config(2001, guild_id=200, mode="general")

        g100 = assistant_db.list_channel_configs(guild_id=100)
        g0 = assistant_db.list_channel_configs(guild_id=0)
        gall = assistant_db.list_channel_configs(guild_id=None)

        self.assertEqual([r["channel_id"] for r in g100], [1001])
        self.assertEqual([r["channel_id"] for r in g0], [10])
        self.assertEqual([r["channel_id"] for r in gall], [10, 1001, 2001])


class TestCrossGuildPersonalMemoryIsolation(_TempAssistantDbTestCase):
    def test_legacy_migration_adds_guild_id_column(self):
        # Recreate a legacy memories table without guild_id in a separate temp DB.
        with patch.dict(os.environ, {"DB_NAME": "legacy_mem.db"}):
            legacy_path = self.root / "legacy_mem.db"
            conn = sqlite3.connect(legacy_path)
            conn.execute(
                """
                CREATE TABLE memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_name TEXT,
                    user_id INTEGER DEFAULT 0,
                    scope TEXT NOT NULL DEFAULT 'shared',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO memories (user_name, user_id, scope, content, created_at) "
                "VALUES ('OldUser', 55, 'personal', 'legacy note', '2025-01-01 00:00:00')"
            )
            conn.commit()
            conn.close()

            assistant_db.init_db()
            row = assistant_db.get_memory_by_id(1)
            self.assertIsNotNone(row)
            self.assertEqual(row["guild_id"], 0)

    def test_guild_mod_isolated_while_same_guild_mod_and_owner_allowed(self):
        created = assistant_db.save_memory(
            "Guild B 私人偏好",
            user_name="UserB",
            user_id=202,
            guild_id=200,
            scope="personal",
        )
        self.assertTrue(created["ok"])
        pid = created["id"]
        self.assertEqual(assistant_db.get_memory_by_id(pid)["guild_id"], 200)

        # Guild A mod CANNOT edit or delete Guild B personal memory
        deny_edit = assistant_db.save_memory(
            "跨服偷改",
            user_name="ModA",
            user_id=301,
            replace_id=pid,
            is_admin_or_owner=True,
            requester_guild_id=100,
            is_bot_owner=False,
        )
        self.assertFalse(deny_edit["ok"])
        self.assertEqual(deny_edit["status"], "forbidden")

        deny_del, _, _ = assistant_db.delete_memory_with_permission(
            pid,
            requester_id=301,
            requester_name="ModA",
            is_admin_or_owner=True,
            requester_guild_id=100,
            is_bot_owner=False,
        )
        self.assertFalse(deny_del)
        self.assertIsNotNone(assistant_db.get_memory_by_id(pid))

        # Same-guild mod (Guild B) CAN edit personal memory
        allow_edit_b = assistant_db.save_memory(
            "同服管理員整理",
            user_name="ModB",
            user_id=302,
            replace_id=pid,
            is_admin_or_owner=True,
            requester_guild_id=200,
            is_bot_owner=False,
        )
        self.assertTrue(allow_edit_b["ok"])

        # Bot Owner (even from Guild A) CAN edit and delete Guild B personal memory
        allow_owner_edit = assistant_db.save_memory(
            "Owner 整理",
            user_name="Owner",
            user_id=9000,
            replace_id=pid,
            is_admin_or_owner=True,
            requester_guild_id=100,
            is_bot_owner=True,
        )
        self.assertTrue(allow_owner_edit["ok"])

        allow_owner_del, _, _ = assistant_db.delete_memory_with_permission(
            pid,
            requester_id=9000,
            requester_name="Owner",
            is_admin_or_owner=True,
            requester_guild_id=100,
            is_bot_owner=True,
        )
        self.assertTrue(allow_owner_del)
        self.assertIsNone(assistant_db.get_memory_by_id(pid))

    async def test_memory_commands_pass_guild_id_and_owner_flag(self):
        settings = _make_settings(enable_japanese_mode=False, bot_owner_ids=(9000,))
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.none(), help_command=None)
        bot.is_owner = AsyncMock(return_value=False)
        cog = AssistantCog(bot, settings, MagicMock())
        with patch.object(cog.reminder_check_loop, "start"):
            await bot.add_cog(cog)
        try:
            ctx_b_user = _make_ctx(_make_user(202, "UserB"), guild_id=200)
            await cog.memory_command.callback(cog, ctx_b_user, action="add", arg="personal 我愛喝拿鐵")
            mems = assistant_db.get_all_memories(scope="personal", user_id=202)
            self.assertEqual(len(mems), 1)
            self.assertEqual(mems[0]["guild_id"], 200)
            pid = mems[0]["id"]

            # Guild A mod blocked from editing and deleting Guild B personal memory
            ctx_a_mod = _make_ctx(_make_user(301, "ModA", manage_messages=True), guild_id=100)
            await cog.memory_command.callback(cog, ctx_a_mod, action="edit", arg=f"{pid} 跨服改")
            self.assertIn("權限不足", ctx_a_mod.send.call_args.args[0])

            ctx_a_mod.send.reset_mock()
            await cog.forget_shortcut.callback(cog, ctx_a_mod, memory_id=str(pid))
            self.assertIn("權限不足", ctx_a_mod.send.call_args.args[0])

            # Same-guild mod (Guild B) succeeds
            ctx_b_mod = _make_ctx(_make_user(302, "ModB", manage_messages=True), guild_id=200)
            await cog.forget_shortcut.callback(cog, ctx_b_mod, memory_id=str(pid))
            self.assertIn("已從個人長期記憶庫刪除", ctx_b_mod.send.call_args.args[0])
        finally:
            await cog.cog_unload()
            await bot.close()


class TestCardImportDefaultInboxDeck(unittest.IsolatedAsyncioTestCase):
    async def test_card_import_uses_get_default_inbox_deck_name(self):
        slash = SlashFlashcardRpgMixin()
        captured: dict[str, object] = {}

        async def fake_run_cog_command(interaction, cog_name, *, ephemeral, runner, attachments=()):
            cog = MagicMock()
            cog.card_command = MagicMock()
            cog.card_command.callback = AsyncMock()
            await runner(cog, MagicMock())
            captured["kwargs"] = cog.card_command.callback.call_args.kwargs

        slash._run_cog_command = fake_run_cog_command
        expected_deck = "⭐ 自訂測試收集箱"
        with patch.object(flashcard_engine, "get_default_inbox_deck_name", return_value=expected_deck) as mock_inbox:
            await slash.card_import.callback(slash, MagicMock(), deck_name="", text="桜 さくら 櫻花", file=None)

        mock_inbox.assert_called_once()
        self.assertEqual(captured["kwargs"]["subcmd"], "import")
        self.assertEqual(captured["kwargs"]["arg"], f"{expected_deck}\n桜 さくら 櫻花")


if __name__ == "__main__":
    unittest.main()
