"""Tests for P0 Discord tournament scoring engine, AI vision OCR, anti-cross-team locks, and commands."""

import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.ext import commands

import engines.assistant_db as assistant_db
import engines.tournament_engine as tournament_engine
from cogs.tournament_cog import TournamentCog
from cogs.tournament_views import (
    TournamentLeaderboardView,
    TournamentReviewView,
    build_leaderboard_embed,
    build_submission_review_embed,
)
from core.config import BotSettings


class TestTournamentSystem(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = assistant_db.DB_DIR
        self._orig_data = assistant_db.DATA_DIR
        assistant_db.DB_DIR = Path(self._tmp.name)
        assistant_db.DATA_DIR = Path(self._tmp.name)
        assistant_db._initialized_dbs.clear()
        tournament_engine._initialized_tournament_dbs.clear()
        tournament_engine._active_channel_cache.clear()
        assistant_db.init_db()
        tournament_engine.init_tournament_tables()

    def tearDown(self) -> None:
        assistant_db.DB_DIR = self._orig_db
        assistant_db.DATA_DIR = self._orig_data
        assistant_db._initialized_dbs.clear()
        tournament_engine._initialized_tournament_dbs.clear()
        tournament_engine._active_channel_cache.clear()
        self._tmp.cleanup()

    @staticmethod
    def _make_settings(**overrides) -> BotSettings:
        defaults = dict(
            env_file=".env.community",
            bot_instance_name="CommunityBot",
            discord_bot_token="tok",
            gemini_api_key="key",
            target_channel_id=1001,
            enable_japanese_mode=False,
            bot_owner_ids=(999,),
        )
        defaults.update(overrides)
        return BotSettings(**defaults)

    def test_parse_vision_score_json_and_fallback(self):
        r1 = tournament_engine.parse_vision_score_json(
            '```json\n{"score": "428,900", "confidence": "high", "stage_hint": "EP2", "note": "clear"}\n```'
        )
        self.assertEqual(r1["score"], 428900)
        self.assertEqual(r1["confidence"], "high")
        self.assertEqual(r1["stage_hint"], "EP2")

        r2 = tournament_engine.parse_vision_score_json("SCORE: 405,120")
        self.assertEqual(r2["score"], 405120)
        self.assertEqual(r2["confidence"], "medium")

        r3 = tournament_engine.parse_vision_score_json('{"score": null, "confidence": "high", "note": "blurry"}')
        self.assertIsNone(r3["score"])
        self.assertEqual(r3["confidence"], "low")

        r4 = tournament_engine.parse_vision_score_json("")
        self.assertIsNone(r4["score"])

    async def test_same_team_best_score_tiebreak_and_baseline_divider(self):
        tourney = tournament_engine.create_tournament(
            500,
            "進擊的殭屍 EP2 比賽",
            1001,
            baseline_score=400000,
        )
        tid = tourney["id"]
        self.assertEqual(tourney["min_team_size"], 4)
        self.assertEqual(tourney["max_team_size"], 4)
        self.assertEqual(tourney["leaderboard_channel_id"], 0)
        self.assertEqual(tourney["leaderboard_message_id"], 0)

        # Too-few members fails atomic approve_submission even if manually inserted
        s_bad_sz = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[10, 11],
            member_names=["A1", "A2"],
            submitter_id=10,
            submitter_name="A1",
            message_id=7000,
            channel_id=1001,
            video_evidence="https://youtu.be/bad",
            ai_score=450000,
        )
        r_bad_sz = tournament_engine.approve_submission(s_bad_sz["id"], final_score=450000, reviewer_id=999)
        self.assertFalse(r_bad_sz["ok"])
        self.assertEqual(r_bad_sz["error"], "invalid_team_size")

        # Team A [10, 11, 12, 13] with optional team name: 380k -> 415k -> 390k (keeps 415k & preserves team name)
        s1 = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[13, 10, 12, 11],
            member_names=["A4", "A1", "A3", "A2"],
            submitter_id=10,
            submitter_name="A1",
            message_id=7001,
            channel_id=1001,
            video_evidence="https://youtu.be/1",
            team_name="無敵小隊",
            ai_score=380000,
            ai_confidence="high",
        )
        r1 = tournament_engine.approve_submission(s1["id"], final_score=380000, reviewer_id=999)
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["is_qualified"])
        self.assertEqual(r1["best_score"], 380000)
        self.assertEqual(r1["team"]["team_name"], "無敵小隊")

        s2 = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[10, 11, 12, 13],
            member_names=["A1", "A2", "A3", "A4"],
            submitter_id=11,
            submitter_name="A2",
            message_id=7002,
            channel_id=1001,
            video_evidence="https://youtu.be/2",
            team_name="",
            ai_score=415000,
            ai_confidence="high",
        )
        r2 = tournament_engine.approve_submission(s2["id"], final_score=415000, reviewer_id=999)
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["improved"])
        self.assertTrue(r2["is_qualified"])
        self.assertEqual(r2["best_score"], 415000)
        self.assertEqual(r2["team"]["team_name"], "無敵小隊")

        s3 = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[10, 11, 12, 13],
            member_names=["A1", "A2", "A3", "A4"],
            submitter_id=10,
            submitter_name="A1",
            message_id=7003,
            channel_id=1001,
            video_evidence="https://youtu.be/3",
            ai_score=390000,
            ai_confidence="high",
        )
        r3 = tournament_engine.approve_submission(s3["id"], final_score=390000, reviewer_id=999)
        self.assertTrue(r3["ok"])
        self.assertFalse(r3["improved"])
        self.assertEqual(r3["best_score"], 415000)

        # Team B [20, 21, 22, 23] WITHOUT optional team name: 415k achieved AFTER Team A -> ranks #2 on tie
        s4 = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[20, 21, 22, 23],
            member_names=["B1", "B2", "B3", "B4"],
            submitter_id=20,
            submitter_name="B1",
            message_id=7004,
            channel_id=1001,
            video_evidence="https://youtu.be/4",
            ai_score=415000,
            ai_confidence="high",
        )
        tournament_engine.approve_submission(s4["id"], final_score=415000, reviewer_id=999)

        # Team C [30, 31, 32, 33]: 350k (below 400k baseline)
        s5 = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[30, 31, 32, 33],
            member_names=["C1", "C2", "C3", "C4"],
            submitter_id=30,
            submitter_name="C1",
            message_id=7005,
            channel_id=1001,
            video_evidence="https://youtu.be/5",
            ai_score=350000,
            ai_confidence="high",
        )
        tournament_engine.approve_submission(s5["id"], final_score=350000, reviewer_id=999)

        ranked = tournament_engine.get_leaderboard(tid)
        self.assertEqual([t["rank"] for t in ranked], [1, 2, 3])
        self.assertEqual(ranked[0]["member_ids"], [10, 11, 12, 13])
        self.assertEqual(ranked[1]["member_ids"], [20, 21, 22, 23])
        self.assertEqual([t["is_qualified"] for t in ranked], [True, True, False])

        embed = build_leaderboard_embed(tourney, ranked, pending_count=0)
        self.assertIn("400,000 分", embed.description)
        self.assertIn("🥇", embed.description)
        self.assertIn("【無敵小隊】", embed.description)
        self.assertNotIn("【】", embed.description)

        awards = tournament_engine.get_tournament_awards(tid)
        self.assertEqual(awards["champion"]["member_ids"], [10, 11, 12, 13])
        self.assertEqual(len(awards["qualified_teams"]), 2)
        md_out = tournament_engine.format_awards_markdown(tourney, awards)
        csv_out = tournament_engine.format_awards_csv(tourney, awards)
        self.assertIn("415,000", md_out)
        self.assertIn("【無敵小隊】", md_out)
        self.assertIn("team_name", csv_out)
        self.assertIn("yes,yes", csv_out)

    async def test_strict_no_cross_team_lock_and_revoke_unlock(self):
        tourney = tournament_engine.create_tournament(500, "EP2", 1001)
        tid = tourney["id"]

        s1 = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[10, 11, 12, 13],
            member_names=["A1", "A2", "A3", "A4"],
            submitter_id=10,
            submitter_name="A1",
            message_id=8001,
            channel_id=1001,
            video_evidence="https://youtu.be/a",
            ai_score=410000,
        )
        self.assertTrue(tournament_engine.approve_submission(s1["id"], final_score=410000, reviewer_id=999)["ok"])

        # User 10 attempts to enter with [20, 21, 22] -> conflict detected & atomic approve blocked
        s_cross = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[10, 20, 21, 22],
            member_names=["A1", "B1", "B2", "B3"],
            submitter_id=10,
            submitter_name="A1",
            message_id=8002,
            channel_id=1001,
            video_evidence="https://youtu.be/b",
            ai_score=450000,
        )
        conflicts = tournament_engine.check_member_conflicts(tid, [10, 20, 21, 22], s_cross["team_key"])
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["user_id"], 10)

        blocked = tournament_engine.approve_submission(s_cross["id"], final_score=450000, reviewer_id=999)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["error"], "cross_team_conflict")

        # Revoking s1 unlocks User 10 so s_cross can now be approved
        rev = tournament_engine.revoke_submission(s1["id"], reviewer_id=999, review_note="誤@修正")
        self.assertTrue(rev["ok"])
        self.assertEqual(rev["best_score"], 0)
        unblocked = tournament_engine.approve_submission(s_cross["id"], final_score=450000, reviewer_id=999)
        self.assertTrue(unblocked["ok"])
        self.assertEqual(unblocked["best_score"], 450000)

    async def test_submission_validation_vision_persistent_buttons_and_commands(self):
        settings = self._make_settings()
        bot = MagicMock()
        bot.is_owner = AsyncMock(return_value=False)
        bot.user = SimpleNamespace(id=900)
        cog = TournamentCog(bot, MagicMock(), settings, logging.getLogger("test"))

        sub_ch = SimpleNamespace(id=1001)
        bot.get_channel = lambda cid: sub_ch if cid == 1001 else None

        admin_ctx = MagicMock()
        admin_ctx.author = SimpleNamespace(id=999, display_name="Owner", guild_permissions=None)
        admin_ctx.guild = SimpleNamespace(id=500)
        admin_ctx.channel = sub_ch
        admin_ctx.send = AsyncMock()

        # !tourney start sends ONLY 1 confirmation message (no separate leaderboard board message)
        await cog.tourney_command.callback(cog, admin_ctx, action="start", arg="<#1001> 400000 EP2大賽")
        self.assertEqual(admin_ctx.send.await_count, 1)
        active = tournament_engine.get_active_tournament_by_submission_channel(1001)
        self.assertIsNotNone(active)
        self.assertEqual(active["baseline_score"], 400000)
        self.assertEqual(active["min_team_size"], 4)
        self.assertEqual(active["max_team_size"], 4)
        self.assertEqual(active["leaderboard_channel_id"], 0)
        self.assertEqual(active["leaderboard_message_id"], 0)

        # 1. Incomplete submission (missing image, video & < 4 players) -> polite warning, no DB row
        msg_bad = SimpleNamespace(
            id=8101,
            channel=sub_ch,
            author=SimpleNamespace(id=10, display_name="Alice", bot=False),
            mentions=[],
            attachments=[],
            content="幫我看一下這樣可以嗎",
            reply=AsyncMock(),
        )
        self.assertTrue(await cog.handle_submission_message(msg_bad))
        self.assertIn("缺少", msg_bad.reply.call_args.kwargs["content"])
        self.assertIn("4 人固定隊伍", msg_bad.reply.call_args.kwargs["content"])
        self.assertEqual(tournament_engine.list_pending_submissions(active["id"]), [])

        # 1b. Team size > 4 (author + 4 mentions = 5) -> rejected without DB row
        img_att = SimpleNamespace(
            filename="result.png",
            content_type="image/png",
            size=1024,
            url="https://cdn.discordapp.com/attachments/1/2/result.png",
            read=AsyncMock(return_value=b"pngbytes"),
        )
        msg_five = SimpleNamespace(
            id=81015,
            channel=sub_ch,
            author=SimpleNamespace(id=10, display_name="Alice", bot=False),
            mentions=[
                SimpleNamespace(id=11, display_name="A2", bot=False),
                SimpleNamespace(id=12, display_name="A3", bot=False),
                SimpleNamespace(id=13, display_name="A4", bot=False),
                SimpleNamespace(id=14, display_name="A5", bot=False),
            ],
            attachments=[img_att],
            content="<@11> <@12> <@13> <@14> https://youtu.be/five",
            reply=AsyncMock(),
        )
        self.assertTrue(await cog.handle_submission_message(msg_five))
        self.assertIn("4 人固定隊伍", msg_five.reply.call_args.kwargs["content"])
        self.assertEqual(tournament_engine.list_pending_submissions(active["id"]), [])

        # 2. Complete submission WITH 4 members + YouTube URL + image + NO team name -> OCR called, review card posted
        msg_ok = SimpleNamespace(
            id=8102,
            channel=sub_ch,
            author=SimpleNamespace(id=10, display_name="Alice", bot=False),
            mentions=[
                SimpleNamespace(id=11, display_name="Bob", bot=False),
                SimpleNamespace(id=12, display_name="Carol", bot=False),
                SimpleNamespace(id=13, display_name="Dave", bot=False),
            ],
            attachments=[img_att],
            content="<@11> <@12> <@13> https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            jump_url="https://discord.com/channels/500/1001/8102",
            reply=AsyncMock(),
        )
        with patch(
            "engines.tournament_engine.extract_score_from_image_bytes",
            new=AsyncMock(return_value={"score": 432100, "confidence": "high", "stage_hint": "EP2", "note": "OK"}),
        ):
            self.assertTrue(await cog.handle_submission_message(msg_ok))

        pending = tournament_engine.list_pending_submissions(active["id"])
        self.assertEqual(len(pending), 1)
        sub_id = pending[0]["id"]
        self.assertEqual(pending[0]["team_name"], "")
        review_embed_no_name = build_submission_review_embed(active, pending[0])
        self.assertNotIn("隊伍名稱", review_embed_no_name.description)
        self.assertIsInstance(msg_ok.reply.call_args.kwargs["view"], TournamentReviewView)

        # 3. Video attachment (.mp4) + image attachment + optional team name line also works
        vid_att = SimpleNamespace(filename="run.mp4", content_type="video/mp4", size=2048, url="https://cdn/run.mp4")
        msg_vid = SimpleNamespace(
            id=8103,
            channel=sub_ch,
            author=SimpleNamespace(id=20, display_name="E1", bot=False),
            mentions=[
                SimpleNamespace(id=21, display_name="E2", bot=False),
                SimpleNamespace(id=22, display_name="E3", bot=False),
                SimpleNamespace(id=23, display_name="E4", bot=False),
            ],
            attachments=[img_att, vid_att],
            content="隊名：無敵小隊\n<@21> <@22> <@23>",
            jump_url="https://discord.com/channels/500/1001/8103",
            reply=AsyncMock(),
        )
        with patch(
            "engines.tournament_engine.extract_score_from_image_bytes",
            new=AsyncMock(return_value={"score": 395000, "confidence": "high", "stage_hint": "EP2", "note": "OK"}),
        ):
            self.assertTrue(await cog.handle_submission_message(msg_vid))
        all_pending = tournament_engine.list_pending_submissions(active["id"])
        self.assertEqual(len(all_pending), 2)
        self.assertEqual(all_pending[1]["team_name"], "無敵小隊")

        # 4. Non-admin blocked on tourney:approve:{sub_id}; Owner succeeds
        bad_inter = MagicMock()
        bad_inter.data = {"custom_id": f"tourney:approve:{sub_id}"}
        bad_inter.guild_id = 500
        bad_inter.user = SimpleNamespace(id=10, display_name="Alice", guild_permissions=SimpleNamespace(administrator=False, manage_guild=False))
        bad_inter.response = MagicMock(is_done=MagicMock(return_value=False), send_message=AsyncMock())
        await cog._on_tournament_interaction(bad_inter)
        self.assertIn("僅限", bad_inter.response.send_message.call_args.args[0])

        ok_inter = MagicMock()
        ok_inter.data = {"custom_id": f"tourney:approve:{sub_id}"}
        ok_inter.guild_id = 500
        ok_inter.user = SimpleNamespace(id=999, display_name="Owner", guild_permissions=None)
        ok_inter.response = MagicMock(is_done=MagicMock(return_value=False), edit_message=AsyncMock())
        ok_inter.followup = MagicMock(send=AsyncMock())
        await cog._on_tournament_interaction(ok_inter)
        ok_inter.response.edit_message.assert_awaited_once()

        # Approve second submission (has optional team name)
        ok_inter2 = MagicMock()
        ok_inter2.data = {"custom_id": f"tourney:approve:{all_pending[1]['id']}"}
        ok_inter2.guild_id = 500
        ok_inter2.user = SimpleNamespace(id=999, display_name="Owner", guild_permissions=None)
        ok_inter2.response = MagicMock(is_done=MagicMock(return_value=False), edit_message=AsyncMock())
        ok_inter2.followup = MagicMock(send=AsyncMock())
        await cog._on_tournament_interaction(ok_inter2)

        # 5. !tourney rename sets / clears optional team name on team #1
        admin_ctx.send = AsyncMock()
        await cog.tourney_command.callback(cog, admin_ctx, action="rename", arg="1 閃電四俠")
        self.assertIn("閃電四俠", admin_ctx.send.call_args.args[0])

        # 6. !rank outputs leaderboard on demand with view, !rank me shows personal team standing
        user_ctx = MagicMock()
        user_ctx.author = SimpleNamespace(id=10, display_name="Alice")
        user_ctx.guild = SimpleNamespace(id=500)
        user_ctx.channel = sub_ch
        user_ctx.send = AsyncMock()
        await cog.rank_command.callback(cog, user_ctx, arg=None)
        self.assertIsInstance(user_ctx.send.call_args.kwargs["view"], TournamentLeaderboardView)
        lb_desc = user_ctx.send.call_args.kwargs["embed"].description
        self.assertIn("432,100", lb_desc)
        self.assertIn("【閃電四俠】", lb_desc)
        self.assertIn("【無敵小隊】", lb_desc)

        admin_ctx.send = AsyncMock()
        await cog.tourney_command.callback(cog, admin_ctx, action="rename", arg="1")
        self.assertIn("已清除", admin_ctx.send.call_args.args[0])

        user_ctx.send = AsyncMock()
        await cog.rank_command.callback(cog, user_ctx, arg="me")
        self.assertIn("432,100", user_ctx.send.call_args.kwargs["embed"].description)

        # 7. !tourney manual rejects wrong team size
        admin_ctx.send = AsyncMock()
        admin_ctx.message = SimpleNamespace(
            id=8199,
            mentions=[SimpleNamespace(id=50, display_name="Solo", bot=False)],
            jump_url="",
        )
        await cog.tourney_command.callback(cog, admin_ctx, action="manual", arg="410000 <@50>")
        self.assertIn("固定 **4** 人", admin_ctx.send.call_args.args[0])

        # 8. !tourney awards and !tourney close
        admin_ctx.send = AsyncMock()
        await cog.tourney_command.callback(cog, admin_ctx, action="awards", arg=None)
        self.assertEqual(len(admin_ctx.send.call_args.kwargs["files"]), 2)

        admin_ctx.send = AsyncMock()
        await cog.tourney_command.callback(cog, admin_ctx, action="close", arg=None)
        self.assertIn("封榜結算", admin_ctx.send.call_args.kwargs["content"])
        self.assertFalse(await cog.handle_submission_message(msg_bad))

    async def test_tournament_cog_registers_with_all_cogs_without_collision(self):
        from cogs.assistant_cog import AssistantCog
        from cogs.boardgame_cog import BoardGameCog
        from cogs.flashcard_cog import FlashcardCog
        from cogs.lifesim_cog import LifeSimCog
        from cogs.rpg_cog import RpgCog
        from cogs.setup_cog import SetupCog
        from cogs.tts_cog import TtsCog
        from cogs.wiki_cog import WikiCog

        bot = commands.Bot(command_prefix="!", intents=discord.Intents.none(), help_command=None)
        settings = self._make_settings(enable_japanese_mode=True)
        lg = MagicMock()
        try:
            with (
                patch.object(AssistantCog, "before_reminder_loop", new=AsyncMock()),
                patch.object(FlashcardCog, "before_daily_push_loop", new=AsyncMock()),
            ):
                for cog in (
                    AssistantCog(bot, settings, lg, gemini_client=None),
                    SetupCog(bot, settings, lg, gemini_client=None),
                    RpgCog(bot, settings, lg, gemini_client=None),
                    BoardGameCog(bot, None, settings, lg),
                    LifeSimCog(bot, None, settings, lg),
                    FlashcardCog(bot, None, settings, lg),
                    WikiCog(bot, None, settings, lg),
                    TtsCog(bot, settings, lg),
                    TournamentCog(bot, None, settings, lg),
                ):
                    await bot.add_cog(cog)
            self.assertIsNotNone(bot.get_command("rank"))
            self.assertIsNotNone(bot.get_command("tourney"))
        finally:
            await bot.close()


if __name__ == "__main__":
    unittest.main()
