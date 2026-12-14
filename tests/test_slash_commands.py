"""Tests for Phase 5 Discord Slash Commands (app_commands), GuardedCommandTree, autocomplete, and !sync."""

import importlib
import logging
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands
from discord.ext import commands

import engines.assistant_db as assistant_db
import engines.boardgame_engine as boardgame_engine
import engines.flashcard_engine as flashcard_engine
import engines.game_wiki_engine as game_wiki_engine
import engines.rpg_engine as rpg_engine
import engines.tournament_engine as tournament_engine
import engines.tts_engine as tts_engine
from cogs.assistant_cog import AssistantCog
from cogs.boardgame_cog import BoardGameCog
from cogs.flashcard_cog import FlashcardCog
from cogs.flashcard_views import FlashcardStudyView
from cogs.lifesim_cog import LifeSimCog
from cogs.rpg_cog import RpgCog
from cogs.setup_cog import SetupCog
from cogs.slash import BotCommandTranslator, _T
from cogs.slash_cog import SlashCog, _InteractionContextAdapter
from cogs.tournament_cog import TournamentCog
from cogs.tts_cog import TtsCog
from cogs.wiki_cog import WikiCog
from core.access_control import GuardedCommandTree
from core.config import BotSettings


class TestSlashCommandsAndTree(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = assistant_db.DB_DIR
        self._orig_data = assistant_db.DATA_DIR
        assistant_db.DB_DIR = Path(self._tmp.name)
        assistant_db.DATA_DIR = Path(self._tmp.name)
        assistant_db._initialized_dbs.clear()
        tournament_engine._initialized_tournament_dbs.clear()
        tournament_engine._active_channel_cache.clear()
        rpg_engine._initialized_rpg_dbs.clear()
        boardgame_engine._initialized_bg_dbs.clear()
        flashcard_engine._initialized_dbs.clear()
        tts_engine._initialized_tts_dbs.clear()
        assistant_db.init_db()
        tournament_engine.init_tournament_tables()
        rpg_engine.init_rpg_tables()
        boardgame_engine.init_boardgame_tables()
        flashcard_engine.init_flashcard_tables()
        tts_engine.init_tts_tables()

    def tearDown(self) -> None:
        assistant_db.DB_DIR = self._orig_db
        assistant_db.DATA_DIR = self._orig_data
        assistant_db._initialized_dbs.clear()
        tournament_engine._initialized_tournament_dbs.clear()
        tournament_engine._active_channel_cache.clear()
        rpg_engine._initialized_rpg_dbs.clear()
        boardgame_engine._initialized_bg_dbs.clear()
        flashcard_engine._initialized_dbs.clear()
        tts_engine._initialized_tts_dbs.clear()
        self._tmp.cleanup()

    @staticmethod
    def _make_settings(**overrides) -> BotSettings:
        defaults = dict(
            env_file=".env.community",
            bot_instance_name="SlashTestBot",
            discord_bot_token="tok",
            gemini_api_key="key",
            target_channel_id=1001,
            enable_japanese_mode=False,
            enable_game_wiki=True,
            enable_board_games=True,
            bot_owner_ids=(999,),
        )
        defaults.update(overrides)
        return BotSettings(**defaults)

    @staticmethod
    def _make_interaction(
        *,
        user_id: int = 999,
        guild_id: int = 500,
        channel_id: int = 1001,
        is_admin: bool = True,
    ) -> MagicMock:
        inter = MagicMock(spec=discord.Interaction)
        inter.id = 88001
        inter.guild_id = guild_id
        inter.guild = SimpleNamespace(
            id=guild_id,
            name="TestGuild",
            get_member=lambda uid: SimpleNamespace(id=uid, display_name=f"User{uid}", guild_permissions=None),
        )
        inter.channel = SimpleNamespace(id=channel_id, name="general")
        inter.user = SimpleNamespace(
            id=user_id,
            display_name=f"User{user_id}",
            name=f"user{user_id}",
            guild_permissions=SimpleNamespace(administrator=is_admin, manage_guild=is_admin),
        )
        inter.response = MagicMock()
        inter.response.is_done = MagicMock(return_value=False)
        inter.response.defer = AsyncMock()
        inter.response.send_message = AsyncMock()
        inter.followup = MagicMock()
        inter.followup.send = AsyncMock(return_value=SimpleNamespace(id=99001, edit=AsyncMock()))
        return inter

    async def test_guarded_command_tree_blocks_blacklisted_user_but_allows_owner(self):
        settings = self._make_settings(bot_owner_ids=(999,))
        bot = commands.Bot(
            command_prefix="!",
            intents=discord.Intents.none(),
            help_command=None,
            tree_cls=GuardedCommandTree,
        )
        bot.settings = settings
        try:
            assistant_db.add_bot_blacklist(42, guild_id=500, reason="spam")
            assistant_db.add_bot_blacklist(999, guild_id=0, reason="should_ignore_owner")

            blocked_inter = self._make_interaction(user_id=42, guild_id=500, is_admin=False)
            allowed = await bot.tree.interaction_check(blocked_inter)
            self.assertFalse(allowed)
            blocked_inter.response.send_message.assert_awaited_once()
            self.assertIn("無法使用", blocked_inter.response.send_message.call_args.args[0])

            owner_inter = self._make_interaction(user_id=999, guild_id=500, is_admin=True)
            self.assertTrue(await bot.tree.interaction_check(owner_inter))
        finally:
            await bot.close()

    async def test_interaction_context_adapter_strips_none_and_finalizes_silent_handler(self):
        inter = self._make_interaction()
        bot = MagicMock()
        ctx = _InteractionContextAdapter(bot, inter, ephemeral=True)

        await ctx.send("hello", embed=None, embeds=None, view=None, file=None, files=None, allowed_mentions=None)
        kwargs = inter.followup.send.call_args.kwargs
        self.assertEqual(kwargs["content"], "hello")
        self.assertTrue(kwargs["ephemeral"])
        self.assertTrue(kwargs["wait"])
        for removed in ("embed", "embeds", "view", "file", "files", "allowed_mentions"):
            self.assertNotIn(removed, kwargs)
        self.assertEqual(ctx.sent_count, 1)

        inter2 = self._make_interaction()
        ctx2 = _InteractionContextAdapter(bot, inter2, ephemeral=False)
        await ctx2.finalize()
        self.assertTrue(inter2.followup.send.call_args.kwargs["ephemeral"])
        self.assertIn("未啟用", inter2.followup.send.call_args.args[0])

    async def test_slash_cog_registers_all_cogs_without_collision_and_lists_13_commands(self):
        settings = self._make_settings(enable_japanese_mode=True)
        bot = commands.Bot(
            command_prefix="!",
            intents=discord.Intents.none(),
            help_command=None,
            tree_cls=GuardedCommandTree,
        )
        bot.settings = settings
        lg = MagicMock()
        try:
            with (
                patch.object(AssistantCog, "cog_load", new=AsyncMock()),
                patch.object(FlashcardCog, "cog_load", new=AsyncMock()),
            ):
                for cog in (
                    AssistantCog(bot, settings, lg, gemini_client=None),
                    SetupCog(bot, settings, lg, gemini_client=None),
                    RpgCog(bot, settings, lg, gemini_client=None),
                    TournamentCog(bot, None, settings, lg),
                    BoardGameCog(bot, None, settings, lg),
                    LifeSimCog(bot, None, settings, lg),
                    FlashcardCog(bot, None, settings, lg),
                    WikiCog(bot, None, settings, lg),
                    TtsCog(bot, settings, lg),
                    SlashCog(bot, settings, lg),
                ):
                    await bot.add_cog(cog)

            self.assertIsNotNone(bot.get_command("sync"))
            top_names = {cmd.name for cmd in bot.tree.get_commands()}
            expected = {
                "tourney",
                "rank",
                "wiki",
                "channel",
                "blacklist",
                "admin",
                "help",
                "remind",
                "todo",
                "memory",
                "feedback",
                "play",
                "move",
                "life",
                "tts",
                "voice",
                "card",
                "rpg",
                "lore",
            }
            self.assertEqual(top_names, expected)

            name_re = re.compile(r"^[-_\w]{1,32}$")

            def _validate_node(obj: dict, path: str = "") -> None:
                cname = obj.get("name", "")
                desc = obj.get("description", "")
                self.assertTrue(name_re.match(cname) and cname == cname.lower(), f"Invalid name {path}/{cname}")
                self.assertTrue(1 <= len(desc) <= 100, f"Invalid description length at {path}/{cname}: {desc!r}")
                opts = obj.get("options", [])
                self.assertLessEqual(len(opts), 25, f"Too many options at {path}/{cname}")
                for opt in opts:
                    _validate_node(opt, f"{path}/{cname}")

            for cmd in bot.tree.get_commands():
                self.assertIsNone(
                    cmd.default_permissions,
                    f"/{cmd.name} should not set default_member_permissions so Discord shows it cleanly in / autocomplete",
                )
                _validate_node(cmd.to_dict(bot.tree))
        finally:
            await bot.close()

    async def test_slash_admin_workflows_tourney_channel_blacklist_wiki_autocomplete_and_sync(self):
        settings = self._make_settings()
        bot = commands.Bot(
            command_prefix="!",
            intents=discord.Intents.none(),
            help_command=None,
            tree_cls=GuardedCommandTree,
        )
        bot.settings = settings
        lg = logging.getLogger("test_slash")
        try:
            with patch.object(AssistantCog, "cog_load", new=AsyncMock()):
                asst_cog = AssistantCog(bot, settings, lg, gemini_client=None)
                tourney_cog = TournamentCog(bot, None, settings, lg)
                wiki_cog = WikiCog(bot, None, settings, lg)
                slash_cog = SlashCog(bot, settings, lg)
                await bot.add_cog(asst_cog)
                await bot.add_cog(tourney_cog)
                await bot.add_cog(wiki_cog)
                await bot.add_cog(slash_cog)

            # 1. /tourney start & /tourney manual (4 players) & /rank
            inter_start = self._make_interaction(user_id=999)
            sub_ch = SimpleNamespace(id=2002, name="tourney-sub")
            await slash_cog.tourney_start.callback(
                slash_cog, inter_start, channel=sub_ch, baseline=400000, name="EP2測試賽"
            )
            self.assertIn("已開賽", inter_start.followup.send.call_args.kwargs["content"])

            members = [SimpleNamespace(id=u, display_name=f"P{u}", bot=False) for u in (11, 12, 13, 14)]
            inter_manual = self._make_interaction(user_id=999)
            await slash_cog.tourney_manual.callback(
                slash_cog,
                inter_manual,
                score=425000,
                member1=members[0],
                member2=members[1],
                member3=members[2],
                member4=members[3],
            )
            self.assertIn("425,000", inter_manual.followup.send.call_args.kwargs["content"])

            inter_rank = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.rank_slash.callback(slash_cog, inter_rank, me=False, page=1)
            self.assertIn("425,000", inter_rank.followup.send.call_args.kwargs["embed"].description)

            # 1b. Autocomplete for /tourney rename/dq (team_id) & revoke (submission_id) and /help tourney
            team_choices = await slash_cog.tourney_team_id_autocomplete(
                self._make_interaction(user_id=999),
                "",
            )
            self.assertEqual(len(team_choices), 1)
            self.assertEqual(team_choices[0].value, 1)
            self.assertIn("425,000分", team_choices[0].name)

            sub_choices = await slash_cog.tourney_submission_id_autocomplete(
                self._make_interaction(user_id=999),
                "",
            )
            self.assertEqual(len(sub_choices), 1)
            self.assertEqual(sub_choices[0].value, 1)
            self.assertIn("投稿 #1", sub_choices[0].name)

            inter_help = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.help_slash.callback(slash_cog, inter_help, topic="tourney")
            self.assertIn("社群比賽活動", inter_help.followup.send.call_args.kwargs["embed"].title)

            # 2. /channel bind & flag, and /blacklist list
            inter_bind = self._make_interaction(user_id=999)
            await slash_cog.channel_bind.callback(slash_cog, inter_bind, target=sub_ch, mode="rpg")
            self.assertIn("rpg", inter_bind.followup.send.call_args.kwargs["content"])

            inter_flag = self._make_interaction(user_id=999)
            await slash_cog.channel_flag.callback(
                slash_cog, inter_flag, flag_name="autoreply", state="off", target=sub_ch
            )
            self.assertIn("autoreply", inter_flag.followup.send.call_args.kwargs["content"])

            inter_bl = self._make_interaction(user_id=999)
            await slash_cog.blacklist_list.callback(slash_cog, inter_bl)
            self.assertIn("黑名單", inter_bl.followup.send.call_args.kwargs["embed"].title)

            # 3. /wiki autocomplete & disabled Cog fallback
            with patch.object(
                game_wiki_engine,
                "suggest_wiki_entries",
                return_value=[{"title": "進擊的殭屍 EP2", "id": "ep2"}],
            ):
                choices = await slash_cog.wiki_query_autocomplete(
                    self._make_interaction(user_id=11, is_admin=False),
                    "EP2",
                )
            self.assertEqual(len(choices), 1)
            self.assertIsInstance(choices[0], app_commands.Choice)
            self.assertEqual(choices[0].value, "進擊的殭屍 EP2")

            settings.enable_game_wiki = False
            self.assertEqual(
                await slash_cog.wiki_query_autocomplete(self._make_interaction(), "EP2"),
                [],
            )

            # Disabled optional module returns clean ephemeral notice
            inter_play = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.play_slash.callback(slash_cog, inter_play, game="lobby", opponent="default")
            self.assertIn("未啟用", inter_play.response.send_message.call_args.args[0])

            # 4. !sync (guild for admin, global gated to owner only)
            bot.tree.copy_global_to = MagicMock()
            bot.tree.sync = AsyncMock(
                return_value=[SimpleNamespace(name="tourney"), SimpleNamespace(name="rank")]
            )

            admin_ctx = MagicMock()
            admin_ctx.guild = SimpleNamespace(id=500, name="TestGuild")
            admin_ctx.author = SimpleNamespace(
                id=123,
                guild_permissions=SimpleNamespace(administrator=True, manage_guild=True),
            )
            admin_ctx.send = AsyncMock()
            await slash_cog.sync_command.callback(slash_cog, admin_ctx, scope="guild")
            bot.tree.copy_global_to.assert_called_once_with(guild=admin_ctx.guild)
            sync_reply = admin_ctx.send.call_args.args[0]
            self.assertIn("已即時同步", sync_reply)
            self.assertIn("`/tourney`", sync_reply)
            self.assertIn("`/rank`", sync_reply)

            admin_ctx.send = AsyncMock()
            await slash_cog.sync_command.callback(slash_cog, admin_ctx, scope="global")
            self.assertIn("僅限機器人擁有者", admin_ctx.send.call_args.args[0])

            owner_ctx = MagicMock()
            owner_ctx.guild = SimpleNamespace(id=500, name="TestGuild")
            owner_ctx.author = SimpleNamespace(id=999, guild_permissions=None)
            owner_ctx.send = AsyncMock()
            await slash_cog.sync_command.callback(slash_cog, owner_ctx, scope="global")
            self.assertIn("已全域同步", owner_ctx.send.call_args.args[0])
        finally:
            await bot.close()

    async def test_slash_full_parity_wiki_games_tts_voice_card_rpg_lore_and_attachments(self):
        settings = self._make_settings(
            enable_japanese_mode=True,
            enable_flashcard_mode=True,
            enable_voice_tts=True,
            tts_channel_id=1002,
            general_channel_id=1003,
        )
        bot = commands.Bot(
            command_prefix="!",
            intents=discord.Intents.none(),
            help_command=None,
            tree_cls=GuardedCommandTree,
        )
        bot.settings = settings
        lg = logging.getLogger("test_slash_full")
        try:
            with (
                patch.object(AssistantCog, "cog_load", new=AsyncMock()),
                patch.object(FlashcardCog, "cog_load", new=AsyncMock()),
            ):
                asst_cog = AssistantCog(bot, settings, lg, gemini_client=None)
                rpg_cog = RpgCog(bot, settings, lg, gemini_client=None)
                bg_cog = BoardGameCog(bot, None, settings, lg)
                fc_cog = FlashcardCog(bot, None, settings, lg)
                wiki_cog = WikiCog(bot, None, settings, lg)
                tts_cog = TtsCog(bot, settings, lg)
                slash_cog = SlashCog(bot, settings, lg)
                for cog in (asst_cog, rpg_cog, bg_cog, fc_cog, wiki_cog, tts_cog, slash_cog):
                    await bot.add_cog(cog)

            # 1. /wiki search & browse
            inter_w_search = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.wiki_search.callback(slash_cog, inter_w_search, query=None)
            self.assertIn("知識庫", inter_w_search.followup.send.call_args.kwargs["embed"].title)

            # 2. /play, /move
            inter_play = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.play_slash.callback(slash_cog, inter_play, game="lobby", opponent="default")
            self.assertIn("遊戲大廳", inter_play.followup.send.call_args.kwargs["embed"].title)

            inter_move = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.move_slash.callback(slash_cog, inter_move, coord="d3")
            self.assertIn("棋局", inter_move.followup.send.call_args.kwargs["content"])

            # 3. /tts status, /tts say fallback, /voice set autocomplete, /voice clone_guide
            inter_tts = self._make_interaction(user_id=11, is_admin=False)
            with patch.object(tts_cog.synthesizer, "check_f5_health", new=AsyncMock(return_value=None)):
                await slash_cog.tts_status.callback(slash_cog, inter_tts)
            self.assertIn("語音朗讀", inter_tts.followup.send.call_args.kwargs["embed"].title)

            voice_choices = await slash_cog.voice_set_autocomplete(
                self._make_interaction(user_id=11, is_admin=False),
                "Nanami",
            )
            self.assertGreaterEqual(len(voice_choices), 1)
            self.assertEqual(voice_choices[0].value, "ja-JP-NanamiNeural")

            inter_vc_guide = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.voice_clone_guide.callback(slash_cog, inter_vc_guide)
            self.assertIn("聲線", inter_vc_guide.followup.send.call_args.kwargs["embed"].title)

            # 4. /card decks, autocomplete & /card daily status
            deck_choices = await slash_cog.card_deck_autocomplete(
                self._make_interaction(user_id=11, is_admin=False),
                "",
            )
            self.assertGreaterEqual(len(deck_choices), 1)

            inter_decks = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.card_decks.callback(slash_cog, inter_decks)
            self.assertIn("牌組清單", inter_decks.followup.send.call_args.kwargs["embed"].title)

            # 5. /rpg start (creates thread via adapter.message.create_thread), /rpg roll, save/load autocomplete, /rpg sheet attachment, /lore
            thread_obj = SimpleNamespace(
                id=7777,
                mention="<#7777>",
                send=AsyncMock(),
            )
            inter_rpg_start = self._make_interaction(user_id=11, is_admin=False)
            inter_rpg_start.channel = SimpleNamespace(
                id=1001,
                name="general",
                create_thread=AsyncMock(return_value=thread_obj),
            )
            await slash_cog.rpg_start.callback(slash_cog, inter_rpg_start, topic="廢棄實驗室")
            inter_rpg_start.channel.create_thread.assert_awaited_once()
            self.assertIn("<#7777>", inter_rpg_start.followup.send.call_args.kwargs["content"])
            thread_obj.send.assert_awaited_once()

            inter_roll = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.rpg_roll.callback(slash_cog, inter_roll, dice_expr="2d6")
            self.assertIn("擲骰結果", inter_roll.followup.send.call_args.kwargs["embed"].title)

            rpg_engine.join_rpg_party(1001, 11, "User11")
            inter_save = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.rpg_save.callback(slash_cog, inter_save, save_name="第一章")
            self.assertIn("保存", inter_save.followup.send.call_args.kwargs["embed"].title)

            save_choices = await slash_cog.rpg_save_name_autocomplete(
                self._make_interaction(user_id=11, is_admin=False),
                "一",
            )
            self.assertEqual(len(save_choices), 1)
            self.assertEqual(save_choices[0].value, "第一章")

            # Attachment forwarding via /rpg sheet
            sheet_att = SimpleNamespace(
                filename="hero.txt",
                size=128,
                read=AsyncMock(return_value="姓名：艾莉絲\n職業：法師\n背景：星界旅者".encode("utf-8")),
            )
            inter_sheet = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.rpg_sheet.callback(slash_cog, inter_sheet, sheet_text=None, file=sheet_att)
            self.assertIn("艾莉絲", inter_sheet.followup.send.call_args.kwargs["embed"].title)

            # /lore add & list
            inter_lore_add = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.lore_add.callback(slash_cog, inter_lore_add, keywords="星露草", content="解毒藥草")
            self.assertIn("星露草", inter_lore_add.followup.send.call_args.kwargs["content"])

            inter_lore_list = self._make_interaction(user_id=11, is_admin=False)
            await slash_cog.lore_list.callback(slash_cog, inter_lore_list)
            self.assertIn("設定集", inter_lore_list.followup.send.call_args.kwargs["embed"].title)
        finally:
            await bot.close()

    async def test_auto_sync_hash_persistence_skip_change_and_clear(self):
        settings = self._make_settings()
        bot = commands.Bot(
            command_prefix="!",
            intents=discord.Intents.none(),
            help_command=None,
            tree_cls=GuardedCommandTree,
            application_id=777000,
        )
        bot.settings = settings
        lg = logging.getLogger("test_auto_sync")
        try:
            slash_cog = SlashCog(bot, settings, lg)
            await bot.add_cog(slash_cog)

            g1 = SimpleNamespace(id=501, name="GuildOne")
            g2 = SimpleNamespace(id=502, name="GuildTwo")
            bot._connection._guilds = {501: g1, 502: g2}
            bot.tree.copy_global_to = MagicMock()
            bot.tree.sync = AsyncMock(
                return_value=[SimpleNamespace(name="help"), SimpleNamespace(name="wiki")]
            )
            bot.tree.clear_commands = MagicMock()

            # 1. First startup auto-sync updates both guilds and persists identical hash
            synced_n, skipped_n = await slash_cog.auto_sync_all_guilds()
            self.assertEqual((synced_n, skipped_n), (2, 0))
            self.assertEqual(bot.tree.sync.await_count, 2)
            sig = await slash_cog.compute_tree_signature_async()
            self.assertEqual(assistant_db.get_slash_sync_hash(501), sig)
            self.assertEqual(assistant_db.get_slash_sync_hash(502), sig)

            # 2. Second run with unchanged command tree performs 0 Discord API syncs
            bot.tree.sync.reset_mock()
            bot.tree.copy_global_to.reset_mock()
            synced_2, skipped_2 = await slash_cog.auto_sync_all_guilds()
            self.assertEqual((synced_2, skipped_2), (0, 2))
            bot.tree.sync.assert_not_awaited()
            bot.tree.copy_global_to.assert_not_called()

            # 3. Joining a new guild triggers auto_sync_guild once, then skips on repeat
            g3 = SimpleNamespace(id=503, name="NewGuild")
            self.assertTrue(await slash_cog.auto_sync_guild(g3))
            self.assertEqual(bot.tree.sync.await_count, 1)
            self.assertFalse(await slash_cog.auto_sync_guild(g3))
            self.assertEqual(bot.tree.sync.await_count, 1)

            # 4. Simulated code/command change changes signature -> re-syncs only stale/changed guilds
            assistant_db.set_slash_sync_hash(501, "outdated_hash_value")
            bot.tree.sync.reset_mock()
            synced_3, skipped_3 = await slash_cog.auto_sync_guild(g1), 0
            self.assertTrue(synced_3)
            self.assertEqual(bot.tree.sync.await_count, 1)
            self.assertEqual(assistant_db.get_slash_sync_hash(501), sig)

            # 5. Manual !sync clear wipes DB hash so next auto-sync re-populates it; !sync guild stores hash
            owner = SimpleNamespace(id=999, guild_permissions=None)
            clear_msg = await slash_cog._sync_slash_commands(guild=g1, scope="clear", actor=owner)
            self.assertIn("清除", clear_msg)
            self.assertIsNone(assistant_db.get_slash_sync_hash(501))

            guild_msg = await slash_cog._sync_slash_commands(guild=g1, scope="guild", actor=owner)
            self.assertIn("已即時同步", guild_msg)
            self.assertEqual(assistant_db.get_slash_sync_hash(501), sig)
        finally:
            await bot.close()

    async def test_adapter_never_leaks_ephemeral_followup_to_public_channel(self):
        bot = MagicMock()
        not_found_exc = discord.NotFound(SimpleNamespace(status=404, reason="Unknown Webhook"), "Unknown Webhook")

        # Ephemeral adapter send MUST NOT fall back to public channel.send
        inter_priv = self._make_interaction()
        inter_priv.channel = SimpleNamespace(id=1001, send=AsyncMock())
        inter_priv.followup.send = AsyncMock(side_effect=not_found_exc)
        ctx_priv = _InteractionContextAdapter(bot, inter_priv, ephemeral=True, invoked_with="voice")
        res = await ctx_priv.send("secret voice list")
        self.assertIsNone(res)
        inter_priv.channel.send.assert_not_awaited()

        # Public adapter explicitly overriding ephemeral=True in send MUST NOT leak either
        inter_mix = self._make_interaction()
        inter_mix.channel = SimpleNamespace(id=1001, send=AsyncMock())
        inter_mix.followup.send = AsyncMock(side_effect=not_found_exc)
        ctx_mix = _InteractionContextAdapter(bot, inter_mix, ephemeral=False, invoked_with="rank")
        res_mix = await ctx_mix.send("private detail", ephemeral=True)
        self.assertIsNone(res_mix)
        inter_mix.channel.send.assert_not_awaited()

        # finalize() is always ephemeral -> MUST NOT fall back to public channel.send
        await ctx_mix.finalize("僅自己可見錯誤")
        inter_mix.channel.send.assert_not_awaited()

        # Public ephemeral=False send keeps channel.send fallback (e.g. long-running /card quiz)
        inter_pub = self._make_interaction()
        inter_pub.channel = SimpleNamespace(id=1001, send=AsyncMock(return_value=SimpleNamespace(id=123)))
        inter_pub.followup.send = AsyncMock(side_effect=not_found_exc)
        ctx_pub = _InteractionContextAdapter(bot, inter_pub, ephemeral=False, invoked_with="quiz")
        sent_pub = await ctx_pub.send("public quiz round")
        self.assertIsNotNone(sent_pub)
        inter_pub.channel.send.assert_awaited_once()
        self.assertNotIn("ephemeral", inter_pub.channel.send.call_args.kwargs)

    async def test_prefix_deprecation_redirect_and_anti_collision(self):
        settings = self._make_settings(
            enable_japanese_mode=False,
            enable_flashcard_mode=False,
            enable_game_wiki=True,
            enable_board_games=True,
            enable_voice_tts=True,
            bot_owner_ids=(9000,),
            disable_prefix_commands=True,
        )
        owner_user = SimpleNamespace(
            id=9000, display_name="Owner", bot=False, guild_permissions=SimpleNamespace(administrator=True)
        )
        normal_user = SimpleNamespace(
            id=111, display_name="Player", bot=False, guild_permissions=SimpleNamespace(administrator=False)
        )
        blocked_user = SimpleNamespace(
            id=777, display_name="Blocked", bot=False, guild_permissions=SimpleNamespace(administrator=False)
        )
        assistant_db.add_bot_blacklist(777, guild_id=500, reason="spam")

        sys.modules.pop("bot", None)
        try:
            with (
                patch("core.config.init_runtime_env", return_value=".env.example"),
                patch("core.config.load_settings", return_value=settings),
                patch("google.genai.Client", return_value=MagicMock()),
            ):
                bot_mod = importlib.import_module("bot")

            # Register cogs synchronously onto bot_mod.bot so real bot.get_command() resolves names & aliases
            with (
                patch.object(AssistantCog, "cog_load", new=AsyncMock()),
            ):
                await bot_mod.bot.add_cog(AssistantCog(bot_mod.bot, settings, MagicMock(), gemini_client=None))
                await bot_mod.bot.add_cog(TournamentCog(bot_mod.bot, None, settings, MagicMock()))
                await bot_mod.bot.add_cog(WikiCog(bot_mod.bot, None, settings, MagicMock()))
                await bot_mod.bot.add_cog(BoardGameCog(bot_mod.bot, None, settings, MagicMock()))
                await bot_mod.bot.add_cog(TtsCog(bot_mod.bot, settings, MagicMock()))
                await bot_mod.bot.add_cog(SlashCog(bot_mod.bot, settings, MagicMock()))

            target_ch = SimpleNamespace(id=1001, guild=SimpleNamespace(id=500), send=AsyncMock())
            other_ch = SimpleNamespace(id=9999, guild=SimpleNamespace(id=500), send=AsyncMock())
            guild_obj = SimpleNamespace(id=500)

            with (
                patch.object(bot_mod.bot, "process_commands", new=AsyncMock()) as mock_proc,
                patch.object(bot_mod, "handle_general_chat", new=AsyncMock()) as mock_chat,
            ):
                # 1. !voice -> native reply redirect mentioning /voice + privacy hint, NO process_commands
                m_voice = SimpleNamespace(
                    id=101, author=normal_user, guild=guild_obj, channel=target_ch,
                    content="!voice", clean_content="!voice", attachments=[], stickers=[],
                )
                await bot_mod.on_message(m_voice)
                mock_proc.assert_not_awaited()
                target_ch.send.assert_awaited_once()
                voice_msg = target_ch.send.call_args.args[0]
                self.assertIn("/voice panel", voice_msg)
                self.assertIn("僅您自己可見", voice_msg)
                self.assertFalse(target_ch.send.call_args.kwargs["mention_author"])
                self.assertEqual(target_ch.send.call_args.kwargs["reference"].message_id, 101)

                # 2. !voiceclone -> redirect mentioning /voice clone_guide & /voice clone_submit
                target_ch.send.reset_mock()
                m_clone = SimpleNamespace(
                    id=102, author=normal_user, guild=guild_obj, channel=target_ch,
                    content="!voiceclone", clean_content="!voiceclone", attachments=[], stickers=[],
                )
                await bot_mod.on_message(m_clone)
                clone_msg = target_ch.send.call_args.args[0]
                self.assertIn("/voice clone_guide", clone_msg)
                self.assertIn("/voice clone_submit", clone_msg)

                # 3. Alias !排行 -> redirects to /rank; !wiki -> /wiki
                target_ch.send.reset_mock()
                m_rank = SimpleNamespace(
                    id=103, author=normal_user, guild=guild_obj, channel=other_ch,
                    content="!排行", clean_content="!排行", attachments=[], stickers=[],
                )
                await bot_mod.on_message(m_rank)
                other_ch.send.assert_awaited_once()
                self.assertIn("/rank", other_ch.send.call_args.args[0])

                # 4. Non-command punctuation / unknown text -> completely ignored
                target_ch.send.reset_mock()
                for noisy in ("!!!", "!??", "! notacommand", "!nonexistent_xyz"):
                    m_noise = SimpleNamespace(
                        id=104, author=normal_user, guild=guild_obj, channel=target_ch,
                        content=noisy, clean_content=noisy, attachments=[], stickers=[],
                    )
                    await bot_mod.on_message(m_noise)
                target_ch.send.assert_not_awaited()

                # 5. Channel-scoped command (!wiki / !play) in non-target channel -> anti-collision ignore for normal user
                other_ch.send.reset_mock()
                m_other_wiki = SimpleNamespace(
                    id=105, author=normal_user, guild=guild_obj, channel=other_ch,
                    content="!wiki test", clean_content="!wiki test", attachments=[], stickers=[],
                )
                await bot_mod.on_message(m_other_wiki)
                other_ch.send.assert_not_awaited()

                # Owner still gets redirect even in non-target channel
                m_owner_wiki = SimpleNamespace(
                    id=106, author=owner_user, guild=guild_obj, channel=other_ch,
                    content="!wiki test", clean_content="!wiki test", attachments=[], stickers=[],
                )
                await bot_mod.on_message(m_owner_wiki)
                other_ch.send.assert_awaited_once()

                # 6. Blacklisted user typing !help gets zero reply
                target_ch.send.reset_mock()
                m_bl = SimpleNamespace(
                    id=107, author=blocked_user, guild=guild_obj, channel=target_ch,
                    content="!help", clean_content="!help", attachments=[], stickers=[],
                )
                await bot_mod.on_message(m_bl)
                target_ch.send.assert_not_awaited()
                mock_proc.assert_not_awaited()
                mock_chat.assert_not_awaited()
        finally:
            bot_mod_ref = sys.modules.pop("bot", None)
            if bot_mod_ref is not None and hasattr(bot_mod_ref, "bot"):
                try:
                    await bot_mod_ref.bot.close()
                except Exception:
                    pass

    async def test_slash_ephemeral_and_public_matrix_and_flashcard_view_edit(self):
        settings = self._make_settings(enable_japanese_mode=True, enable_flashcard_mode=True, enable_voice_tts=True)
        bot = commands.Bot(
            command_prefix="!",
            intents=discord.Intents.none(),
            help_command=None,
            tree_cls=GuardedCommandTree,
        )
        bot.settings = settings
        lg = logging.getLogger("test_ephemeral_matrix")
        try:
            slash_cog = SlashCog(bot, settings, lg)
            await bot.add_cog(slash_cog)

            def _make_mock_cog(method_names: tuple[str, ...]) -> MagicMock:
                cog = MagicMock()
                for mname in method_names:
                    setattr(cog, mname, SimpleNamespace(callback=AsyncMock()))
                return cog

            mock_cogs = {
                "AssistantCog": _make_mock_cog(
                    ("help_command", "memory_command", "remind_command", "list_reminds_shortcut", "feedback_command", "todo_command")
                ),
                "WikiCog": _make_mock_cog(("wiki_command",)),
                "TtsCog": _make_mock_cog(("voice_command", "voiceclone_command", "tts_command")),
                "TournamentCog": _make_mock_cog(("rank_command", "tourney_command")),
                "FlashcardCog": _make_mock_cog(("card_command",)),
                "RpgCog": _make_mock_cog(("rpg_command", "sheet_command")),
            }
            bot.get_cog = MagicMock(side_effect=lambda name: mock_cogs.get(name))

            async def _invoke_and_check_ephemeral(fn, expected_ephemeral: bool, **kwargs) -> None:
                inter = self._make_interaction(user_id=999, is_admin=True)
                await fn(slash_cog, inter, **kwargs)
                inter.response.defer.assert_awaited_once_with(ephemeral=expected_ephemeral)

            # Public by default (per user preference)
            await _invoke_and_check_ephemeral(slash_cog.help_slash.callback, False)
            await _invoke_and_check_ephemeral(slash_cog.help_slash.callback, True, private=True)
            await _invoke_and_check_ephemeral(slash_cog.voice_clone_guide.callback, False)
            await _invoke_and_check_ephemeral(slash_cog.memory_list.callback, False)
            await _invoke_and_check_ephemeral(slash_cog.memory_add.callback, False, content="測試記憶", scope="me")
            await _invoke_and_check_ephemeral(slash_cog.memory_edit.callback, False, memory_id=1, content="修改")
            await _invoke_and_check_ephemeral(slash_cog.memory_del.callback, False, memory_id=1)
            await _invoke_and_check_ephemeral(slash_cog.remind_add.callback, False, time_spec="10m", content="喝水")
            await _invoke_and_check_ephemeral(slash_cog.remind_every.callback, False, schedule="daily", content="早安", time_spec="09:00")
            await _invoke_and_check_ephemeral(slash_cog.remind_list.callback, False)
            await _invoke_and_check_ephemeral(slash_cog.remind_del.callback, False, remind_id=1)
            await _invoke_and_check_ephemeral(slash_cog.wiki_search.callback, False, query=None)
            await _invoke_and_check_ephemeral(slash_cog.wiki_search.callback, True, query="test", private=True)
            await _invoke_and_check_ephemeral(slash_cog.wiki_browse.callback, False)
            await _invoke_and_check_ephemeral(slash_cog.wiki_browse.callback, True, private=True)
            await _invoke_and_check_ephemeral(slash_cog.rank_slash.callback, False, me=False, page=1)
            await _invoke_and_check_ephemeral(slash_cog.card_daily.callback, False, action="now")
            await _invoke_and_check_ephemeral(slash_cog.rpg_status.callback, False)
            await _invoke_and_check_ephemeral(slash_cog.rpg_sheet.callback, False)

            # Private (ephemeral=True)
            fake_audio = SimpleNamespace(filename="voice.wav", size=1024)
            fake_members = [SimpleNamespace(id=u) for u in (1, 2, 3, 4)]
            await _invoke_and_check_ephemeral(slash_cog.voice_panel.callback, True)
            await _invoke_and_check_ephemeral(slash_cog.voice_list.callback, True)
            await _invoke_and_check_ephemeral(
                slash_cog.voice_clone_submit.callback, True, audio=fake_audio, transcript="大家好這是測試音檔"
            )
            await _invoke_and_check_ephemeral(slash_cog.voice_clone_manage.callback, True, action="list")
            await _invoke_and_check_ephemeral(slash_cog.feedback_submit.callback, True, category="bug", content="回報測試")
            await _invoke_and_check_ephemeral(slash_cog.feedback_list.callback, True)
            await _invoke_and_check_ephemeral(slash_cog.feedback_view.callback, True, feedback_id=1)
            await _invoke_and_check_ephemeral(slash_cog.todo_list.callback, True)
            await _invoke_and_check_ephemeral(slash_cog.todo_add.callback, True, item="買牛奶")
            await _invoke_and_check_ephemeral(slash_cog.todo_done.callback, True, todo_id=1)
            await _invoke_and_check_ephemeral(slash_cog.todo_del.callback, True, todo_id=1)
            await _invoke_and_check_ephemeral(slash_cog.wiki_add.callback, True, keywords="詞", content="內容")
            await _invoke_and_check_ephemeral(slash_cog.wiki_replace.callback, True, target="詞", new_content="新內容")
            await _invoke_and_check_ephemeral(slash_cog.wiki_import.callback, True, topic="測試", text="內容")
            await _invoke_and_check_ephemeral(slash_cog.wiki_list.callback, True)
            await _invoke_and_check_ephemeral(slash_cog.rank_slash.callback, True, me=True, page=1)
            await _invoke_and_check_ephemeral(slash_cog.rank_slash.callback, True, me=False, page=1, private=True)
            await _invoke_and_check_ephemeral(
                slash_cog.tourney_manual.callback,
                True,
                score=410000,
                member1=fake_members[0],
                member2=fake_members[1],
                member3=fake_members[2],
                member4=fake_members[3],
            )
            await _invoke_and_check_ephemeral(slash_cog.card_study.callback, True)
            await _invoke_and_check_ephemeral(slash_cog.card_due.callback, True)
            await _invoke_and_check_ephemeral(slash_cog.card_add.callback, True, content="桜 さくら 櫻花")
            await _invoke_and_check_ephemeral(slash_cog.card_generate.callback, True, topic="旅遊", count=3)
            await _invoke_and_check_ephemeral(slash_cog.card_import.callback, True, text="桜 さくら 櫻花")
            await _invoke_and_check_ephemeral(slash_cog.card_daily.callback, True, action="status")
            await _invoke_and_check_ephemeral(slash_cog.card_daily.callback, True, action="on", time_hhmm="09:00")
            await _invoke_and_check_ephemeral(slash_cog.card_daily.callback, True, action="off")
            await _invoke_and_check_ephemeral(slash_cog.rpg_status.callback, True, private=True)
            await _invoke_and_check_ephemeral(slash_cog.rpg_sheet.callback, True, private=True)

            # FlashcardStudyView.on_select_deck uses edit_message + ephemeral followup without touching interaction.message.edit
            deck1 = flashcard_engine.get_or_create_deck("DeckOne")
            deck2 = flashcard_engine.get_or_create_deck("DeckTwo")
            card = flashcard_engine.add_card(deck1["id"], "猫", "ねこ", "貓")
            view = FlashcardStudyView(bot, MagicMock(), settings, lg, 11, deck1["id"], card)
            deck_inter = MagicMock()
            deck_inter.data = {"values": [str(deck2["id"])]}
            deck_inter.response = MagicMock()
            deck_inter.response.edit_message = AsyncMock()
            deck_inter.followup = MagicMock()
            deck_inter.followup.send = AsyncMock()
            deck_inter.message = MagicMock()
            deck_inter.message.edit = AsyncMock()
            await view.on_select_deck(deck_inter)
            deck_inter.response.edit_message.assert_awaited_once()
            deck_inter.followup.send.assert_awaited_once()
            self.assertTrue(deck_inter.followup.send.call_args.kwargs["ephemeral"])
            deck_inter.message.edit.assert_not_awaited()
        finally:
            await bot.close()

    async def test_slash_i18n_translator_and_rich_choices_validation(self):
        # _T length validation guards
        with self.assertRaises(ValueError):
            _T("", "有效的中文")
        with self.assertRaises(ValueError):
            _T("valid en", "")
        with self.assertRaises(ValueError):
            _T("x" * 101, "有效的中文")
        with self.assertRaises(ValueError):
            _T("valid en", "字" * 101)

        settings = self._make_settings(enable_japanese_mode=True)
        bot = commands.Bot(
            command_prefix="!",
            intents=discord.Intents.none(),
            help_command=None,
            tree_cls=GuardedCommandTree,
            application_id=777001,
        )
        bot.settings = settings
        lg = logging.getLogger("test_slash_i18n")
        try:
            slash_cog = SlashCog(bot, settings, lg)
            await bot.add_cog(slash_cog)

            sig_without_translator = await slash_cog.compute_tree_signature_async()
            translator = BotCommandTranslator()
            await bot.tree.set_translator(translator)

            # Non-Chinese locales fall back to None (English default)
            ctx_dummy = app_commands.TranslationContext(
                location=app_commands.TranslationContextLocation.other,
                data=None,
            )
            self.assertIsNone(
                await translator.translate(_T("English", "中文"), discord.Locale.american_english, ctx_dummy)
            )
            self.assertIsNone(
                await translator.translate(_T("English", "中文"), discord.Locale.japanese, ctx_dummy)
            )
            self.assertEqual(
                await translator.translate(_T("English", "中文"), discord.Locale.taiwan_chinese, ctx_dummy),
                "中文",
            )
            self.assertEqual(
                await translator.translate(_T("English", "中文"), discord.Locale.chinese, ctx_dummy),
                "中文",
            )

            cmds = bot.tree.get_commands()
            self.assertEqual(len(cmds), 19)

            def _validate_translated_node(node: dict, path: str = "") -> None:
                cname = node.get("name", "")
                desc = node.get("description", "")
                self.assertTrue(1 <= len(desc) <= 100, f"Bad EN description at {path}/{cname}: {desc!r}")
                desc_locs = node.get("description_localizations") or {}
                for loc_key in ("zh-TW", "zh-CN"):
                    loc_val = desc_locs.get(loc_key, "")
                    self.assertTrue(
                        1 <= len(loc_val) <= 100,
                        f"Missing/invalid {loc_key} description at {path}/{cname}: {loc_val!r}",
                    )

                for ch in node.get("choices") or ():
                    ch_name = ch.get("name", "")
                    self.assertTrue(
                        1 <= len(ch_name) <= 100,
                        f"Bad EN choice name at {path}/{cname}: {ch_name!r}",
                    )
                    ch_locs = ch.get("name_localizations") or {}
                    for loc_key in ("zh-TW", "zh-CN"):
                        ch_loc_val = ch_locs.get(loc_key, "")
                        self.assertTrue(
                            1 <= len(ch_loc_val) <= 100,
                            f"Missing/invalid {loc_key} choice name at {path}/{cname}/{ch.get('value')}: {ch_loc_val!r}",
                        )

                for opt in node.get("options") or ():
                    _validate_translated_node(opt, f"{path}/{cname}")

            help_payload = None
            for cmd in cmds:
                self.assertIsNone(cmd.default_permissions)
                payload = await cmd.get_translated_payload(bot.tree, bot.tree.translator)
                _validate_translated_node(payload)
                if cmd.name == "help":
                    help_payload = payload

            self.assertIsNotNone(help_payload)
            topic_opt = next(o for o in help_payload["options"] if o["name"] == "topic")
            topic_values = [c["value"] for c in topic_opt["choices"]]
            self.assertEqual(
                topic_values,
                ["overview", "wiki", "game", "tts", "jp", "rpg", "lore", "tools", "tourney", "admin"],
            )
            for ch in topic_opt["choices"]:
                self.assertIn(" — ", ch["name"])
                self.assertIn(" — ", ch["name_localizations"]["zh-TW"])
                self.assertIn(" — ", ch["name_localizations"]["zh-CN"])

            sig_with_translator = await slash_cog.compute_tree_signature_async()
            self.assertNotEqual(sig_without_translator, sig_with_translator)
        finally:
            await bot.close()


if __name__ == "__main__":
    unittest.main()
