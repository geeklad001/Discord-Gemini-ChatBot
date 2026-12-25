"""Phase 2 regression tests: Wiki autocomplete, Modal security/defer, staging TOCTOU, non-blocking images, and Tournament isolation/atomicity."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.ext import commands

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cogs.slash_cog import SlashCog
from cogs.tournament_cog import TournamentCog
from cogs.wiki.modals import (
    WikiApproveEditModal,
    WikiEditProposalModal,
    WikiNewEntryModal,
    WikiRejectReasonModal,
)
from cogs.wiki.review_views import WikiPendingReviewView
from cogs.wiki.search_views import WikiSearchView
from cogs.wiki_cog import WikiCog
from core.access_control import GuardedCommandTree
from core.config import BotSettings
from engines import assistant_db, game_wiki_engine, tournament_engine
from engines.game_wiki import staging


def _make_settings(**overrides) -> BotSettings:
    defaults = dict(
        env_file=".env.community",
        bot_instance_name="Phase2TestBot",
        discord_bot_token="tok",
        gemini_api_key="key",
        target_channel_id=1001,
        enable_japanese_mode=False,
        enable_flashcard_mode=False,
        enable_game_wiki=True,
        wiki_require_approval=True,
        enable_board_games=False,
        enable_voice_tts=False,
        enable_safety_guardrail=True,
        bot_owner_ids=(9000,),
    )
    defaults.update(overrides)
    return BotSettings(**defaults)


def _make_interaction(
    *,
    user_id: int = 101,
    guild_id: int = 500,
    channel_id: int = 1001,
    bot=None,
) -> MagicMock:
    inter = MagicMock(spec=discord.Interaction)
    inter.client = bot
    inter.guild_id = guild_id
    inter.user = SimpleNamespace(
        id=user_id,
        display_name=f"User{user_id}",
        guild_permissions=SimpleNamespace(administrator=False, manage_guild=False),
    )
    inter.channel = SimpleNamespace(id=channel_id)
    inter.message = SimpleNamespace(
        jump_url=f"https://discord.com/channels/{guild_id}/{channel_id}/55",
        edit=AsyncMock(),
    )
    inter.response = MagicMock()
    inter.response.is_done = MagicMock(return_value=False)
    inter.response.defer = AsyncMock()
    inter.response.send_message = AsyncMock()
    inter.response.edit_message = AsyncMock()
    inter.followup = MagicMock()
    inter.followup.send = AsyncMock()
    inter.edit_original_response = AsyncMock()
    return inter


class TestPhase2WikiTourneyFixes(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp.name)

        self._orig_db_dir = assistant_db.DB_DIR
        self._orig_data_dir = assistant_db.DATA_DIR
        self._orig_imports_dir = assistant_db.IMPORTS_DIR
        self._orig_media_dir = assistant_db.MEDIA_DIR
        assistant_db.DB_DIR = self.tmp_root
        assistant_db.DATA_DIR = self.tmp_root
        assistant_db.IMPORTS_DIR = self.tmp_root / "imports"
        assistant_db.MEDIA_DIR = self.tmp_root / "media"
        assistant_db._initialized_dbs.clear()
        staging._initialized_staging_dbs.clear()
        tournament_engine._initialized_tournament_dbs.clear()
        tournament_engine._active_channel_cache.clear()

        self.wiki_dir = self.tmp_root / "game_wiki"
        self.wiki_dir.mkdir(parents=True, exist_ok=True)
        self.char_csv = self.wiki_dir / "character_translations_tw.csv"
        self.comm_md = self.wiki_dir / "community_contributions.md"
        (self.wiki_dir / "sample.md").write_text(
            "---\n"
            "id: evo_flask\n"
            "category: evolution\n"
            "name_zh: 燒瓶\n"
            "source: 測試\n"
            "updated_at: 2026-01-01\n"
            "freshness: stable\n"
            "keywords: [燒瓶, 藥水瓶]\n"
            "related_ids: []\n"
            "---\n"
            "【測試 — 燒瓶】\n"
            "- **說明**：原始內容。\n",
            encoding="utf-8",
        )
        self._orig_wiki_dir = game_wiki_engine.WIKI_DIR
        self._orig_char_csv = game_wiki_engine.CHAR_CSV_PATH
        self._orig_comm_path = game_wiki_engine.COMMUNITY_WIKI_PATH
        game_wiki_engine.WIKI_DIR = self.wiki_dir
        game_wiki_engine.CHAR_CSV_PATH = self.char_csv
        game_wiki_engine.COMMUNITY_WIKI_PATH = self.comm_md
        game_wiki_engine._WIKI_CACHE["mtimes"] = {}
        game_wiki_engine._WIKI_CACHE["entries"] = []
        game_wiki_engine._WIKI_CACHE["entries_by_id"] = {}

        self._env_patch = patch.dict(os.environ, {"DB_NAME": "phase2_test.db"})
        self._env_patch.start()
        assistant_db.init_db()
        staging.init_wiki_staging_tables()
        tournament_engine.init_tournament_tables()
        game_wiki_engine.load_wiki_entries(force_reload=True)

    def tearDown(self) -> None:
        self._env_patch.stop()
        assistant_db.DB_DIR = self._orig_db_dir
        assistant_db.DATA_DIR = self._orig_data_dir
        assistant_db.IMPORTS_DIR = self._orig_imports_dir
        assistant_db.MEDIA_DIR = self._orig_media_dir
        assistant_db._initialized_dbs.clear()
        staging._initialized_staging_dbs.clear()
        tournament_engine._initialized_tournament_dbs.clear()
        tournament_engine._active_channel_cache.clear()
        game_wiki_engine.WIKI_DIR = self._orig_wiki_dir
        game_wiki_engine.CHAR_CSV_PATH = self._orig_char_csv
        game_wiki_engine.COMMUNITY_WIKI_PATH = self._orig_comm_path
        game_wiki_engine._WIKI_CACHE["mtimes"] = {}
        game_wiki_engine._WIKI_CACHE["entries"] = []
        game_wiki_engine._WIKI_CACHE["entries_by_id"] = {}
        game_wiki_engine.load_wiki_entries(force_reload=True)
        self._tmp.cleanup()

    async def test_wiki_autocomplete_uses_name_zh_for_empty_and_search_queries(self):
        settings = _make_settings()
        bot = commands.Bot(
            command_prefix="!",
            intents=discord.Intents.none(),
            help_command=None,
            tree_cls=GuardedCommandTree,
        )
        bot.settings = settings
        try:
            wiki_cog = WikiCog(bot, None, settings, logging.getLogger("test_p2"))
            slash_cog = SlashCog(bot, settings, logging.getLogger("test_p2"))
            await bot.add_cog(wiki_cog)
            await bot.add_cog(slash_cog)

            inter = _make_interaction(user_id=11, guild_id=500, bot=bot)
            # Empty query reads load_wiki_entries -> uses name_zh
            empty_choices = await slash_cog.wiki_query_autocomplete(inter, "")
            values_empty = [c.value for c in empty_choices]
            self.assertIn("目錄", values_empty)
            self.assertIn("燒瓶", values_empty)

            # Non-empty search query reads suggest_wiki_entries -> uses name_zh, fallback title/id, dedup
            with patch.object(
                game_wiki_engine,
                "suggest_wiki_entries",
                return_value=[
                    {"id": "e1", "name_zh": "火焰法師"},
                    {"id": "e1_dup", "name_zh": "火焰法師"},
                    {"id": "e2", "title": "舊格式標題"},
                    {"id": "fallback_id_only"},
                ],
            ):
                q_choices = await slash_cog.wiki_query_autocomplete(inter, "火")
            self.assertEqual([c.value for c in q_choices], ["火焰法師", "舊格式標題", "fallback_id_only"])
        finally:
            await bot.close()

    async def test_tourney_start_and_scan_cross_guild_and_channel_isolation(self):
        settings = _make_settings()
        bot = MagicMock()
        bot.settings = settings
        bot.is_owner = AsyncMock(return_value=False)
        cog = TournamentCog(bot, None, settings, logging.getLogger("test_p2"))

        own_ch = SimpleNamespace(id=1001, guild=SimpleNamespace(id=500), fetch_message=AsyncMock())
        other_guild_ch = SimpleNamespace(id=2002, guild=SimpleNamespace(id=999), fetch_message=AsyncMock())
        wrong_own_ch = SimpleNamespace(id=1002, guild=SimpleNamespace(id=500), fetch_message=AsyncMock())

        def _get_channel(cid: int):
            return {1001: own_ch, 2002: other_guild_ch, 1002: wrong_own_ch}.get(cid)

        bot.get_channel = MagicMock(side_effect=_get_channel)
        bot.fetch_channel = AsyncMock(side_effect=_get_channel)

        admin_guild = SimpleNamespace(
            id=500,
            get_channel_or_thread=lambda cid: own_ch if cid == 1001 else (wrong_own_ch if cid == 1002 else None),
        )
        ctx = MagicMock()
        ctx.author = SimpleNamespace(id=9000, display_name="Owner", guild_permissions=None)
        ctx.guild = admin_guild
        ctx.channel = own_ch
        ctx.send = AsyncMock()

        # tourney start rejects channel from another guild
        await cog.tourney_command.callback(cog, ctx, action="start", arg="<#2002> 400000 跨服測試賽")
        self.assertIn("不屬於目前伺服器", ctx.send.call_args.args[0])
        self.assertIsNone(tournament_engine.get_active_tournament_for_guild(500))

        # tourney start succeeds for channel in ctx.guild
        ctx.send.reset_mock()
        await cog.tourney_command.callback(cog, ctx, action="start", arg="<#1001> 400000 本服測試賽")
        self.assertIn("已開賽", ctx.send.call_args.args[0])

        # /tourney scan rejects link from another guild (URL guild id mismatch)
        ctx.send.reset_mock()
        await cog.tourney_command.callback(
            cog, ctx, action="scan", arg="https://discord.com/channels/999/1001/123456789012345678"
        )
        self.assertIn("其他伺服器", ctx.send.call_args.args[0])
        own_ch.fetch_message.assert_not_awaited()

        # /tourney scan rejects link from wrong channel in same guild
        ctx.send.reset_mock()
        await cog.tourney_command.callback(
            cog, ctx, action="scan", arg="https://discord.com/channels/500/1002/123456789012345678"
        )
        self.assertIn("綁定的投稿頻道", ctx.send.call_args.args[0])
        wrong_own_ch.fetch_message.assert_not_awaited()

        # /tourney scan rejects bare message ID if fetched channel guild mismatches
        own_ch_spoofed = SimpleNamespace(id=1001, guild=SimpleNamespace(id=777), fetch_message=AsyncMock())
        bot.get_channel = MagicMock(return_value=own_ch_spoofed)
        ctx.send.reset_mock()
        await cog.tourney_command.callback(cog, ctx, action="scan", arg="123456789012345678")
        self.assertIn("不屬於目前伺服器", ctx.send.call_args.args[0])
        own_ch_spoofed.fetch_message.assert_not_awaited()

    def test_tournament_atomic_approve_and_reject_transitions(self):
        tourney = tournament_engine.create_tournament(500, "AtomicTest", 1001)
        tid = tourney["id"]

        s1 = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[1, 2, 3, 4],
            member_names=["P1", "P2", "P3", "P4"],
            submitter_id=1,
            submitter_name="P1",
            message_id=9001,
            channel_id=1001,
            video_evidence="https://youtu.be/1",
            ai_score=410000,
        )
        rej = tournament_engine.reject_submission(s1["id"], reviewer_id=9000, review_note="模糊")
        self.assertTrue(rej["ok"])
        self.assertEqual(rej["submission"]["status"], "rejected")

        # Approving an already-rejected submission MUST fail
        bad_app = tournament_engine.approve_submission(s1["id"], final_score=410000, reviewer_id=9000)
        self.assertFalse(bad_app["ok"])
        self.assertEqual(bad_app["error"], "not_pending")
        self.assertEqual(tournament_engine.get_submission(s1["id"])["status"], "rejected")

        # Re-rejecting an already-rejected submission MUST fail
        bad_rej2 = tournament_engine.reject_submission(s1["id"], reviewer_id=9000)
        self.assertFalse(bad_rej2["ok"])
        self.assertEqual(bad_rej2["error"], "not_pending")

        s2 = tournament_engine.create_submission(
            tournament_id=tid,
            member_ids=[1, 2, 3, 4],
            member_names=["P1", "P2", "P3", "P4"],
            submitter_id=1,
            submitter_name="P1",
            message_id=9002,
            channel_id=1001,
            video_evidence="https://youtu.be/2",
            ai_score=420000,
        )
        ok_app = tournament_engine.approve_submission(s2["id"], final_score=420000, reviewer_id=9000)
        self.assertTrue(ok_app["ok"])

        # Rejecting an already-approved submission MUST fail
        bad_rej = tournament_engine.reject_submission(s2["id"], reviewer_id=9000)
        self.assertFalse(bad_rej["ok"])
        self.assertEqual(bad_rej["error"], "already_approved")
        self.assertEqual(tournament_engine.get_submission(s2["id"])["status"], "approved")

    async def test_all_four_wiki_modals_block_blacklisted_and_review_modals_recheck_permission_and_defer(self):
        settings = _make_settings()
        bot = MagicMock()
        bot.settings = settings
        bot.is_owner = AsyncMock(return_value=False)

        assistant_db.add_bot_blacklist(666, guild_id=500, reason="abuse")

        entry = game_wiki_engine.load_wiki_entries()[0]
        sub = game_wiki_engine.create_wiki_pending_submission(
            action_type="add",
            proposed_title="新詞條測試",
            proposed_body="內容測試",
            submitter_id=101,
            submitter_name="User101",
        )
        is_reviewer_called = []

        def _is_reviewer(inter):
            is_reviewer_called.append(inter.user.id)
            return inter.user.id == 9000

        parent_view = WikiPendingReviewView(
            submissions=[sub],
            is_reviewer_fn=_is_reviewer,
            bot=bot,
            settings=settings,
        )
        parent_view.message = SimpleNamespace(edit=AsyncMock())

        edit_modal = WikiEditProposalModal(entry)
        edit_modal.body_input._value = "修改後的內容"
        new_modal = WikiNewEntryModal()
        new_modal.title_input._value = "新標題"
        new_modal.body_input._value = "新內容"
        approve_modal = WikiApproveEditModal(sub, parent_view)
        approve_modal.body_input._value = "核准內容"
        reject_modal = WikiRejectReasonModal(sub, parent_view)
        reject_modal.reason_input._value = "退回理由"

        # 1. Blacklisted user blocked on ALL 4 modals
        for modal in (edit_modal, new_modal, approve_modal, reject_modal):
            bl_inter = _make_interaction(user_id=666, guild_id=500, bot=bot)
            await modal.on_submit(bl_inter)
            bl_inter.response.send_message.assert_awaited_once()
            self.assertIn("無法使用", bl_inter.response.send_message.call_args.args[0])
            bl_inter.response.defer.assert_not_awaited()
        self.assertEqual(game_wiki_engine.count_wiki_pending_submissions("pending"), 1)
        self.assertFalse(self.comm_md.exists())

        # 2. Non-reviewer blocked on WikiApproveEditModal & WikiRejectReasonModal
        for modal in (approve_modal, reject_modal):
            user_inter = _make_interaction(user_id=123, guild_id=500, bot=bot)
            await modal.on_submit(user_inter)
            user_inter.response.send_message.assert_awaited_once()
            self.assertIn("🔒", user_inter.response.send_message.call_args.args[0])
            user_inter.response.defer.assert_not_awaited()
        self.assertEqual(game_wiki_engine.get_wiki_pending_submission(sub["id"])["status"], "pending")

        # 3. Authorized reviewer defers ephemerally and responds via followup.send
        ok_inter = _make_interaction(user_id=9000, guild_id=500, bot=bot)
        await approve_modal.on_submit(ok_inter)
        ok_inter.response.defer.assert_awaited_once_with(ephemeral=True)
        ok_inter.followup.send.assert_awaited_once()
        self.assertIn("已微調並核准", ok_inter.followup.send.call_args.kwargs["content"])
        self.assertTrue(ok_inter.followup.send.call_args.kwargs["ephemeral"])

    async def test_review_view_on_approve_defers_before_blocking_write(self):
        settings = _make_settings()
        bot = MagicMock()
        bot.settings = settings
        bot.is_owner = AsyncMock(return_value=False)

        sub = game_wiki_engine.create_wiki_pending_submission(
            action_type="add",
            proposed_title="Defer測試詞條",
            proposed_body="測試 Defer 順序。",
            submitter_id=101,
            submitter_name="User101",
        )
        view = WikiPendingReviewView(
            submissions=[sub],
            is_reviewer_fn=lambda i: i.user.id == 9000,
            bot=bot,
            settings=settings,
        )
        view.message = SimpleNamespace(edit=AsyncMock())

        order: list[str] = []
        inter = _make_interaction(user_id=9000, guild_id=500, bot=bot)

        async def _track_defer(*args, **kwargs):
            order.append("defer")

        inter.response.defer = AsyncMock(side_effect=_track_defer)
        orig_approve = staging.approve_wiki_pending_submission

        def _track_approve(*args, **kwargs):
            order.append("approve")
            return orig_approve(*args, **kwargs)

        approve_btn = [c for c in view.children if isinstance(c, discord.ui.Button) and "核准生效" in (c.label or "")][0]
        with patch.object(game_wiki_engine, "approve_wiki_pending_submission", side_effect=_track_approve):
            await approve_btn.callback(inter)

        self.assertEqual(order, ["defer", "approve"])
        inter.response.defer.assert_awaited_once_with(ephemeral=True)
        view.message.edit.assert_awaited_once()
        inter.followup.send.assert_awaited_once()

    def test_staging_approve_prevents_double_approval_race_and_rolls_back_on_error(self):
        sub = game_wiki_engine.create_wiki_pending_submission(
            action_type="add",
            proposed_title="Race詞條",
            proposed_body="僅應寫入一次。",
            submitter_id=101,
            submitter_name="User101",
        )
        barrier = threading.Barrier(2)
        write_count = 0
        orig_add = staging.add_community_wiki_entries

        def _counting_add(entries, author_name=""):
            nonlocal write_count
            write_count += 1
            return orig_add(entries, author_name=author_name)

        results: list[dict] = []
        res_lock = threading.Lock()

        def _worker():
            barrier.wait()
            r = staging.approve_wiki_pending_submission(sub["id"], reviewer_id=9000, reviewer_name="Owner")
            with res_lock:
                results.append(r)

        with patch.object(staging, "add_community_wiki_entries", side_effect=_counting_add):
            t1 = threading.Thread(target=_worker)
            t2 = threading.Thread(target=_worker)
            t1.start()
            t2.start()
            t1.join()
            t2.join()

        self.assertEqual(sum(1 for r in results if r.get("success")), 1)
        self.assertEqual(sum(1 for r in results if not r.get("success")), 1)
        self.assertEqual(write_count, 1)

        # Rejecting an already-approved submission via update_wiki_pending_status MUST return None
        self.assertIsNone(staging.update_wiki_pending_status(sub["id"], "rejected", reviewer_id=9000))
        self.assertEqual(staging.get_wiki_pending_submission(sub["id"])["status"], "approved")

        # Write failure MUST restore status='pending' and re-raise
        sub2 = game_wiki_engine.create_wiki_pending_submission(
            action_type="add",
            proposed_title="Rollback詞條",
            proposed_body="模擬磁碟失敗。",
            submitter_id=101,
            submitter_name="User101",
        )
        with patch.object(staging, "add_community_wiki_entries", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                staging.approve_wiki_pending_submission(sub2["id"], reviewer_id=9000, reviewer_name="Owner")
        self.assertEqual(staging.get_wiki_pending_submission(sub2["id"])["status"], "pending")

    async def test_search_views_fetches_images_via_asyncio_to_thread(self):
        entry = game_wiki_engine.load_wiki_entries()[0]
        view = WikiSearchView(
            query="燒瓶",
            entries=[entry],
            focused_snippets={entry["id"]: ("內容", False)},
            prefetched_images={entry["id"]: []},
        )
        inter = _make_interaction(user_id=101, guild_id=500)

        calls = []
        orig_to_thread = asyncio.to_thread

        async def _spy_to_thread(func, *args, **kwargs):
            calls.append((func, args))
            return await orig_to_thread(func, *args, **kwargs)

        with patch("cogs.wiki.search_views.asyncio.to_thread", side_effect=_spy_to_thread):
            await view._refresh(inter)

        self.assertTrue(
            any(fn == game_wiki_engine.get_wiki_images_for_entry and args == (entry["id"],) for fn, args in calls)
        )
        inter.response.edit_message.assert_awaited_once()

        calls.clear()
        with patch("cogs.wiki.search_views.asyncio.to_thread", side_effect=_spy_to_thread):
            await view._on_cite_images(inter)
        self.assertTrue(
            any(fn == game_wiki_engine.get_wiki_images_for_entry and args == (entry["id"],) for fn, args in calls)
        )


if __name__ == "__main__":
    unittest.main()
