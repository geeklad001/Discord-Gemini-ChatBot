"""Regression tests for Phase 4: SRS due push, daily word/grammar fallback, quick-save view, and general voice input."""

import logging
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import engines.assistant_db as assistant_db
import engines.flashcard_daily as flashcard_daily
import engines.flashcard_engine as flashcard_engine
from cogs.flashcard_cog import FlashcardCog
from cogs.flashcard_views import DailyLessonSaveView, DailyPushReviewView, JpQuickSaveCardView
from core.chat_pipeline import handle_general_chat, handle_japanese_learning_chat
from core.config import BotSettings
from core.media import build_current_message_media_parts


class TestPhase4JpLearningLoop(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = assistant_db.DB_DIR
        self._orig_data = assistant_db.DATA_DIR
        assistant_db.DB_DIR = Path(self._tmp.name)
        assistant_db.DATA_DIR = Path(self._tmp.name)
        assistant_db._initialized_dbs.clear()
        assistant_db._channel_config_cache.clear()
        flashcard_engine._initialized_dbs.clear()
        assistant_db.init_db()
        flashcard_engine.init_flashcard_tables()

    def tearDown(self) -> None:
        assistant_db.DB_DIR = self._orig_db
        assistant_db.DATA_DIR = self._orig_data
        assistant_db._initialized_dbs.clear()
        assistant_db._channel_config_cache.clear()
        flashcard_engine._initialized_dbs.clear()
        self._tmp.cleanup()

    @staticmethod
    def _make_settings(**overrides) -> BotSettings:
        defaults = dict(
            env_file=".env.test",
            bot_instance_name="TestBot",
            discord_bot_token="tok",
            gemini_api_key="key",
            target_channel_id=1001,
            tts_channel_id=1002,
            general_channel_id=1003,
            enable_japanese_mode=True,
            enable_flashcard_mode=True,
            enable_voice_tts=False,
            enable_general_voice_input=False,
        )
        defaults.update(overrides)
        return BotSettings(**defaults)

    async def test_due_cards_ordering_and_daily_push_srs_vs_lesson_fallback(self):
        deck = flashcard_engine.get_or_create_deck("測試日語")
        c_box3 = flashcard_engine.add_card(deck["id"], "電車", "でんしゃ", "電車")
        c_box1 = flashcard_engine.add_card(deck["id"], "桜", "さくら", "櫻花")
        c_new = flashcard_engine.add_card(deck["id"], "猫", "ねこ", "貓")

        now = datetime.now(assistant_db.TZ_TAIPEI)
        past_1h = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        past_2h = (now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
        with assistant_db.get_conn() as conn:
            conn.execute(
                """INSERT INTO flashcard_progress (user_id, card_id, box, review_count, correct_count, last_reviewed, next_review_at)
                   VALUES (?, ?, 3, 4, 3, ?, ?)""",
                (10, c_box3["id"], past_2h, past_2h),
            )
            conn.execute(
                """INSERT INTO flashcard_progress (user_id, card_id, box, review_count, correct_count, last_reviewed, next_review_at)
                   VALUES (?, ?, 1, 1, 0, ?, ?)""",
                (10, c_box1["id"], past_1h, past_1h),
            )
            conn.commit()

        # No due review cards yet? No, we inserted 2 due cards: Box 1 must come before Box 3, then new
        due = flashcard_engine.get_due_cards(10, deck_id=deck["id"], limit=10, include_new=True)
        self.assertGreaterEqual(len(due), 3)
        self.assertEqual(due[0]["id"], c_box1["id"])
        self.assertEqual(due[1]["id"], c_box3["id"])
        self.assertEqual(due[2]["id"], c_new["id"])

        counts = flashcard_engine.count_due_cards(user_id=None, deck_id=deck["id"])
        self.assertEqual(counts["due_review"], 2)

        # Daily push with due > 0 -> SRS mode
        settings = self._make_settings()
        bot = MagicMock()
        bot.user = SimpleNamespace(id=999)
        cog = FlashcardCog(bot, MagicMock(), settings, logging.getLogger("test"))
        ch = SimpleNamespace(id=1001, send=AsyncMock())

        kind_srs = await cog.run_daily_push_for_channel(1001, force=True, channel_override=ch)
        self.assertEqual(kind_srs, "srs")
        self.assertIsInstance(ch.send.call_args.kwargs["view"], DailyPushReviewView)
        self.assertIn("SRS", ch.send.call_args.kwargs["embed"].title)

        # Clear progress -> 0 due -> Daily Word/Grammar mini-lesson fallback!
        with assistant_db.get_conn() as conn:
            conn.execute("DELETE FROM flashcard_progress")
            conn.commit()

        ch2 = SimpleNamespace(id=1001, send=AsyncMock())
        kind_lesson = await cog.run_daily_push_for_channel(1001, force=True, channel_override=ch2)
        self.assertEqual(kind_lesson, "lesson")
        save_view = ch2.send.call_args.kwargs["view"]
        self.assertIsInstance(save_view, DailyLessonSaveView)
        self.assertIn("每日", ch2.send.call_args.kwargs["embed"].title)

        # One-click save lesson deduplication via add_card_if_not_exists
        inter1 = MagicMock()
        inter1.user = SimpleNamespace(id=10, display_name="UserA")
        inter1.response = MagicMock()
        inter1.response.send_message = AsyncMock()
        await save_view.on_save_lesson.callback(inter1)
        self.assertIn("收錄", inter1.response.send_message.call_args.args[0])

        inter2 = MagicMock()
        inter2.user = SimpleNamespace(id=10, display_name="UserA")
        inter2.response = MagicMock()
        inter2.response.send_message = AsyncMock()
        await save_view.on_save_lesson.callback(inter2)
        self.assertIn("已經有", inter2.response.send_message.call_args.args[0])

    async def test_jp_reply_attaches_quick_save_button_only_to_main_channel(self):
        cands = flashcard_daily.extract_jp_vocab_candidates(
            "今天天氣很好呢！\n• 木漏れ日（こもれび）：穿過樹葉縫隙的陽光\n• 散歩（さんぽ）：散步"
        )
        self.assertGreaterEqual(len(cands), 2)
        self.assertEqual(cands[0]["front"], "木漏れ日")
        self.assertEqual(cands[0]["reading"], "こもれび")

        settings = self._make_settings()
        main_ch = SimpleNamespace(id=1001, send=AsyncMock())
        tts_ch = SimpleNamespace(id=1002, send=AsyncMock())

        class _TypingCM:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return False

        main_ch.typing = lambda: _TypingCM()
        bot = MagicMock()
        bot.user = SimpleNamespace(id=999)
        bot.get_channel = lambda cid: {1001: main_ch, 1002: tts_ch}.get(cid)
        bot.get_cog = lambda _name: None

        msg = SimpleNamespace(
            id=501,
            channel=main_ch,
            guild=SimpleNamespace(id=500),
            author=SimpleNamespace(id=10, display_name="Alice", display_avatar=None),
            clean_content="今天散步很開心",
            content="今天散步很開心",
            attachments=[],
            stickers=[],
            reference=None,
        )

        with (
            patch("core.chat_pipeline.build_chat_history_contents", new=AsyncMock(return_value=["dummy"])),
            patch(
                "core.chat_pipeline.prepare_and_generate_chat_response",
                new=AsyncMock(
                    return_value=("[JP]\n散歩してよかったね。\n[ZH]\n去散步真好呢！\n• 散歩（さんぽ）：散步", "m1")
                ),
            ),
        ):
            await handle_japanese_learning_chat(bot, MagicMock(), settings, msg)

        # TTS channel gets only mirror + pure JP text, NEVER interactive view
        self.assertEqual(tts_ch.send.await_count, 2)
        self.assertNotIn("view", tts_ch.send.await_args_list[1].kwargs)

        # Main channel gets JpQuickSaveCardView
        main_send_kw = main_ch.send.await_args_list[0].kwargs
        self.assertIsInstance(main_send_kw.get("view"), JpQuickSaveCardView)

    async def test_general_channel_voice_input_respects_global_and_channel_flags(self):
        att = SimpleNamespace(
            filename="voice_note.bin",
            content_type="application/octet-stream",
            size=100,
            duration=4.0,
            read=AsyncMock(return_value=b"oggbytes"),
        )
        msg = SimpleNamespace(
            clean_content="",
            content="",
            flags=SimpleNamespace(voice=True),
            attachments=[att],
            stickers=[],
            author=SimpleNamespace(id=10, display_name="Bob"),
        )

        # General-mode prompt omits forced Japanese speaking evaluation
        parts_gen = await build_current_message_media_parts(
            msg,
            context_label="日常群聊",
            enable_audio=True,
            is_japanese_mode=False,
        )
        texts_gen = "\n".join(getattr(p, "text", "") or "" for p in parts_gen)
        self.assertIn("無須強制進行外語發音評分", texts_gen)
        self.assertNotIn("口說回饋", texts_gen)

        # Verify handle_general_chat passes enable_audio=False by default, True when per-channel enabled
        gen_ch = SimpleNamespace(id=1003, send=AsyncMock())

        class _TypingCM:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return False

        gen_ch.typing = lambda: _TypingCM()
        msg.channel = gen_ch
        msg.guild = SimpleNamespace(id=500)
        msg.id = 600
        msg.reference = None

        bot = MagicMock()
        bot.user = SimpleNamespace(id=999)
        bot.get_channel = lambda cid: gen_ch if cid == 1003 else None
        bot.get_cog = lambda _name: None

        seen_enable_audio: list = []

        async def _fake_build_hist(*_args, **kwargs):
            seen_enable_audio.append(kwargs.get("enable_audio"))
            return ["dummy"]

        settings_off = self._make_settings(enable_general_voice_input=False)
        with (
            patch("core.chat_pipeline.build_chat_history_contents", side_effect=_fake_build_hist),
            patch("core.chat_pipeline.prepare_and_generate_chat_response", new=AsyncMock(return_value=("收到！", "m1"))),
        ):
            await handle_general_chat(bot, MagicMock(), settings_off, msg)

        assistant_db.upsert_channel_config(1003, guild_id=500, mode="general", enable_voice_input=1)
        with (
            patch("core.chat_pipeline.build_chat_history_contents", side_effect=_fake_build_hist),
            patch("core.chat_pipeline.prepare_and_generate_chat_response", new=AsyncMock(return_value=("聽到了！", "m1"))),
        ):
            await handle_general_chat(bot, MagicMock(), settings_off, msg)

        self.assertEqual(seen_enable_audio, [False, True])


if __name__ == "__main__":
    unittest.main()
