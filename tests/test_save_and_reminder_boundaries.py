"""Offline RPG and reminder regression tests with isolated SQLite fixtures."""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from cogs.assistant.productivity_commands import AssistantProductivityMixin
from cogs.slash.flashcard_and_rpg import SlashFlashcardRpgMixin
from engines import assistant_db as db
from engines import rpg_engine as rpg


class TemporaryDatabase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        fixture = patch.multiple(db, DB_DIR=root, DATA_DIR=root, IMPORTS_DIR=root / "imports", MEDIA_DIR=root / "media")
        fixture.start()
        self.addCleanup(fixture.stop)
        db.init_db()


class TestSaveScope(TemporaryDatabase):
    def save(self):
        rpg.join_rpg_party(10, 1, "Alice")
        rpg.join_rpg_party(10, 2, "Bob")
        rpg.add_journey_note(10, 1, "Alice", "secret")
        rpg.save_game(10, 1, "Alice", "slot", guild_id=100)

    async def test_autocomplete_list_load_delete_and_resave(self):
        self.save()
        slash = SlashFlashcardRpgMixin()
        slash.bot = Mock()
        for gid, uid, visible in ((100, 1, True), (100, 2, True), (100, 3, False), (200, 1, False)):
            with self.subTest(gid=gid, uid=uid):
                interaction = SimpleNamespace(guild_id=gid, user=SimpleNamespace(id=uid))
                choices = await slash._autocomplete_rpg_saves(interaction, "")
                self.assertEqual([c.value for c in choices], ["slot"] if visible else [])
                self.assertEqual(bool(rpg.list_saves(uid, guild_id=gid)), visible)
                if not visible:
                    self.assertIsNone(rpg.load_game(12, uid, "unknown", "slot", guild_id=gid))
                    self.assertFalse(rpg.delete_save("slot", uid, enable_japanese_mode=True, guild_id=gid))
        self.assertFalse(rpg.delete_save("slot", 2, enable_japanese_mode=False, guild_id=100))
        rpg.leave_rpg_party(10, 2)
        rpg.save_game(10, 1, "Alice", "slot", guild_id=100)
        self.assertEqual(rpg.list_saves(2, guild_id=100), [])
        with self.assertRaises(PermissionError):
            rpg.save_game(10, 3, "Eve", "slot", guild_id=100)
        self.assertIsNone(rpg.get_rpg_character(10, 3))

    def test_same_name_across_guilds(self):
        self.save()
        rpg.join_rpg_party(20, 1, "Alice")
        rpg.save_game(20, 1, "Alice", "slot", guild_id=200)
        self.assertEqual(rpg.load_game(21, 1, "Alice", "slot", guild_id=200)["notes_count"], 0)
        self.assertEqual(rpg.load_game(22, 2, "Bob", "slot", guild_id=100)["notes_count"], 1)
        self.assertTrue(rpg.delete_save("slot", 2, enable_japanese_mode=True, guild_id=100))
        self.assertEqual(len(rpg.list_saves(1, guild_id=200)), 1)

    def test_restores_exact_membership_and_session(self):
        self.save()
        rpg.join_rpg_party(11, 3, "Carol")
        rpg.add_journey_note(11, 3, "Carol", "prior")
        with self.assertRaises(PermissionError):
            rpg.load_game(11, 2, "Bob", "slot", guild_id=100)
        result = rpg.load_game(11, 2, "Bob", "slot", guild_id=100, allow_overwrite_others=True)
        self.assertEqual(result["party_count"], 2)
        self.assertEqual({m["user_id"] for m in rpg.get_all_characters_in_channel(11)}, {1, 2})
        self.assertFalse(rpg.get_rpg_character(11, 3)["is_in_party"])
        self.assertEqual([n["content"] for n in rpg.get_journey_notes(11)], ["secret"])
        self.assertTrue(rpg.is_rpg_session_active(11))

    def test_corruption_keeps_destination(self):
        self.save()
        rpg.add_journey_note(11, 3, "Carol", "prior")
        for column, value in (("party_json", "[]"), ("journey_notes_json", "["),
                              ("journey_notes_json", "[{}]"), ("inventory", "{}"), ("profile_json", "null")):
            with self.subTest(column=column, value=value):
                rpg.save_game(10, 1, "Alice", "slot", guild_id=100)
                with db.get_conn() as conn:
                    conn.execute(f"UPDATE rpg_saves SET {column}=?", (value,))
                with self.assertRaises(ValueError):
                    rpg.load_game(11, 1, "Alice", "slot", guild_id=100)
                self.assertEqual(rpg.get_all_characters_in_channel(11), [])
                self.assertEqual(rpg.get_journey_notes(11)[0]["content"], "prior")

    def test_write_failure_rolls_back_members_notes_and_session(self):
        self.save()
        rpg.join_rpg_party(11, 3, "Carol")
        rpg.add_journey_note(11, 3, "Carol", "prior")
        with db.get_conn() as conn:
            conn.execute("""CREATE TRIGGER stop_session BEFORE INSERT ON rpg_active_sessions
                            BEGIN SELECT RAISE(ABORT, 'abort'); END;""")
        with self.assertRaises(sqlite3.IntegrityError):
            rpg.load_game(11, 1, "Alice", "slot", guild_id=100, allow_overwrite_others=True)
        self.assertEqual([m["user_id"] for m in rpg.get_all_characters_in_channel(11)], [3])
        self.assertEqual(rpg.get_journey_notes(11)[0]["content"], "prior")
        self.assertFalse(rpg.is_rpg_session_active(11))

    def test_legacy_migration_owner_only(self):
        with db.get_conn() as conn:
            conn.execute("""CREATE TABLE rpg_saves (
                id INTEGER PRIMARY KEY, user_id INTEGER, save_name TEXT, char_name TEXT, char_class TEXT,
                hp INTEGER, max_hp INTEGER, inventory TEXT, location TEXT, current_quest TEXT, saved_at TEXT,
                UNIQUE(user_id, save_name))""")
            conn.execute("""INSERT INTO rpg_saves VALUES
                (55,1,'slot','Alice','Mage',80,90,'["key"]','home','rest','2025-01-01')""")
        rpg.init_rpg_tables()
        self.assertFalse(rpg.list_saves(2, guild_id=100))
        self.assertEqual(rpg.list_saves(1, guild_id=100)[0]["id"], 55)
        result = rpg.load_game(20, 1, "Alice", "slot", guild_id=100)
        self.assertEqual(result["inventory"], ["key"])


class TestReminderDispatch(TemporaryDatabase):
    def setUp(self):
        super().setUp()
        self.cog = AssistantProductivityMixin()
        self.cog.logger = Mock()
        self.cog.settings = SimpleNamespace(enable_japanese_mode=False, general_channel_id=555, target_channel_id=666)
        self.cog.bot = SimpleNamespace(get_channel=Mock(return_value=None), fetch_channel=AsyncMock())
        self.cog._reminder_fail_counts = {}
        self.due = (datetime.now(db.TZ_TAIPEI) - timedelta(minutes=1)).isoformat()

    def status(self):
        with db.get_conn() as conn:
            return tuple(conn.execute("SELECT is_active, is_sent, remind_at FROM reminders").fetchone())

    async def test_forbidden_stops_without_public_fallback(self):
        db.add_reminder(77, 1, "Alice", self.due, "private", recurrence_rule="daily")
        error = RuntimeError("forbidden")
        error.status = 403
        self.cog.bot.fetch_channel.side_effect = error
        await self.cog._run_reminder_check_loop()
        self.cog.bot.get_channel.assert_called_once_with(77)
        self.cog.bot.fetch_channel.assert_awaited_once_with(77)
        self.assertEqual(self.status(), (0, 0, self.due))

    async def test_transient_failure_retries_only_original_then_advances(self):
        db.add_reminder(77, 1, "Alice", self.due, "private", recurrence_rule="daily")
        error = RuntimeError("unavailable")
        error.status = 503
        channel = SimpleNamespace(id=77, send=AsyncMock())
        self.cog.bot.fetch_channel.side_effect = [error, channel]
        await self.cog._run_reminder_check_loop()
        self.assertEqual(self.status(), (1, 0, self.due))
        await self.cog._run_reminder_check_loop()
        channel.send.assert_awaited_once()
        self.assertIn("private", self.cog.logger.info.call_args.args[0])
        self.assertGreater(self.status()[2], self.due)
        self.assertFalse(self.cog._reminder_fail_counts)

    async def test_missing_channel_retry_limit(self):
        db.add_reminder(77, 1, "Alice", self.due, "private")
        self.cog.bot.fetch_channel.return_value = None
        for _ in range(4):
            await self.cog._run_reminder_check_loop()
        self.assertEqual(self.cog.bot.fetch_channel.await_count, 3)
        self.assertEqual(self.status(), (0, 0, self.due))
