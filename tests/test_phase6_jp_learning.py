import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from cogs.flashcard_learning_views import DailyLearningView, build_learning_post, send_report
from engines import flashcard_learning as learning


class TestActiveJapaneseLearning(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        db_path = Path(temporary.name) / "learning.db"

        @contextmanager
        def connect():
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            try:
                with conn:
                    yield conn
            finally:
                conn.close()

        override = patch.object(learning, "get_conn", connect)
        override.start()
        self.addCleanup(override.stop)
        with connect() as conn:
            learning.init_learning_tables(conn)
            conn.executescript("""
                CREATE TABLE flashcard_cards (id, deck_id, front, reading, back, example_jp, example_zh, notes);
                CREATE TABLE flashcard_decks (id, name, created_by);
            """)
        self.today = date(2026, 12, 21)
        self.now = datetime(2026, 12, 21, 9, tzinfo=learning.TZ_TAIPEI)

    def enable(self, *, ai=False, level="全部", repeat=2):
        learning.save_schedule(42, enabled=True, push_time="09:00", level=level, repeat_days=repeat, ai_enabled=ai)

    def test_disabled_by_default_and_concurrent_publication(self):
        self.assertFalse(learning.get_schedule(42)["enabled"])
        self.assertIsNone(learning.claim_daily_lesson(42, self.today))
        self.enable()
        learning.save_content_settings(42, new_count=2, review_count=0, grammar=True, topic="人際")
        with ThreadPoolExecutor(max_workers=2) as threads:
            results = list(threads.map(lambda _: learning.claim_daily_lesson(42, self.today), range(2)))
        result, = [value for value in results if value]
        self.assertEqual([lesson["category"] for lesson in result], ["new", "new", "grammar"])
        embed = build_learning_post(self.today, result)
        self.assertEqual(len(embed.fields), 3)
        self.assertTrue(DailyLearningView().is_persistent())
        tomorrow = learning.claim_daily_lesson(42, self.today + timedelta(days=1))
        self.assertFalse({lesson["front"] for lesson in result} & {lesson["front"] for lesson in tomorrow})

    def test_prepared_three_day_horizon_validates_examples_and_revisions(self):
        self.enable(ai=True)
        cfg = learning.get_schedule(42)
        plans = learning.get_missing_plans(cfg, self.today)
        self.assertEqual(len(plans), 3)
        day = next(iter(plans))
        lesson = plans[day][0]
        response = json.dumps([
            {"id": f"{day}:0", "example_jp": f"明日は{lesson['front']}です。", "example_zh": "明天要練習這個詞。"},
            {"id": "invalid", "example_jp": "http://unexpected.test"},
        ])
        prepared = learning.apply_example_response(plans, response)
        self.assertTrue(prepared[day][0]["ai_example"])
        self.assertEqual(learning.apply_example_response(plans, "invalid"), plans)
        learning.store_plans(cfg, prepared, self.today)
        self.assertFalse(learning.get_missing_plans(cfg, self.today))
        self.assertTrue(learning.claim_daily_lesson(42, self.today))
        posted = learning.claim_daily_lesson(42, day)
        self.assertTrue(any(item.get("ai_example") for item in posted))
        self.enable(ai=False)
        learning.store_plans(cfg, prepared, self.today)
        self.assertTrue(learning.get_missing_plans(learning.get_schedule(42), self.today))

    def test_advanced_pool_can_replenish_with_new_ai_words(self):
        self.enable(ai=True, level="N1", repeat=14)
        cfg = learning.get_schedule(42)
        payload = json.dumps([
            {"kind": "word", "front": "殊勝", "reading": "しゅしょう", "meaning": "值得讚許",
             "example_jp": "彼の殊勝な態度に驚いた。", "example_zh": "我驚訝於他值得讚許的態度。",
             "level": "N1", "topic": "人際"},
            {"kind": "word", "front": "忖度", "reading": "ab", "meaning": "揣測",
             "example_jp": "上司の意向を忖度する。", "example_zh": "揣測主管的意向。",
             "level": "N1", "topic": "人際"},
        ])
        learning.store_generated_words(cfg, payload)
        learning.store_generated_words(cfg, payload)
        remaining, _ = learning.generation_seed(cfg)
        self.assertEqual(remaining, 1)
        words = set()
        for offset in range(9):
            day = self.today + timedelta(days=offset)
            selected, = learning.claim_daily_lesson(42, day)
            self.assertNotIn(selected["front"], words)
            words.add(selected["front"])
            learning.finish_daily(42, day, 500 + offset)
        self.assertTrue(selected["ai_word"])
        self.assertEqual(selected["front"], "殊勝")
        self.assertEqual(learning.generation_seed(cfg)[0], 0)

    def test_recent_local_matches_and_preferences_affect_only_eligible_words(self):
        self.enable()
        learning.set_membership(42, 1, True)
        self.assertTrue(learning.set_preferences(42, 1, "N5", "生活"))
        chosen, = learning.claim_daily_lesson(42, self.today)
        self.assertEqual(chosen["level"], "N5")
        tomorrow = self.today + timedelta(days=1)
        selected, = learning.claim_daily_lesson(42, tomorrow, ["お疲れ様でした。", "private-99"])
        self.assertEqual(selected["front"], "お疲れ様")
        self.assertNotIn("private-99", learning.generation_seed(learning.get_schedule(42))[1])

    async def test_independent_opt_in_rating_history_and_weekly_report(self):
        self.enable()
        lesson, = learning.claim_daily_lesson(42, self.today)
        learning.finish_daily(42, self.today, 331)
        self.assertEqual(learning.get_publication_cards(42, 1, 331), [])
        learning.set_membership(42, 1, True)
        learning.set_membership(42, 2, True)
        card, = learning.get_publication_cards(42, 1, 331)
        other, = learning.get_publication_cards(42, 2, 331)
        self.assertTrue(learning.save_word(42, 1, card, self.now))
        self.assertIsNotNone(learning.get_study_card(42, 1, self.today))
        self.assertIsNone(learning.get_study_card(42, 2, self.today))
        self.assertEqual(learning.record_rating(42, 1, card, False, self.now), "2026-12-22")
        self.assertIsNone(learning.record_rating(42, 1, card, True, self.now))
        self.assertEqual(learning.record_rating(42, 2, other, True, self.now), "2026-12-24")
        previous = learning.get_summary(42, 1, self.today - timedelta(days=7))
        self.assertEqual(previous["reviews"], 0)
        summary = learning.get_summary(42, 1, self.today)
        self.assertEqual((summary["reviews"], summary["correct"], summary["saved_this_week"]), (1, 0, 1))
        self.assertEqual(summary["weak"], [lesson["front"]])
        self.assertEqual(learning.get_summary(42, 2, self.today)["saved"], 0)
        history = learning.get_history(42, 1)
        self.assertEqual([len(group) for group in history], [1, 1, 1])
        learning.set_membership(42, 1, False)
        self.assertFalse(learning.save_word(42, 1, card, self.now))
        interaction = AsyncMock()
        interaction.channel_id = 42
        interaction.user.id = 1
        await send_report(interaction, previous=False)
        self.assertTrue(interaction.response.send_message.call_args.kwargs["ephemeral"])
