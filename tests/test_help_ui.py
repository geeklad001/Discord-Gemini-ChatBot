"""Unit and async UI tests for slim /help embeds, topic resolution, HelpView, and AssistantCog.help_command."""

import logging
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
from discord.ext import commands

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cogs.assistant_cog import AssistantCog
from cogs.help_views import HelpView
from cogs.slash_cog import SlashCog
from core.config import BotSettings
from core.help_embeds import (
    build_admin_help_embed,
    build_help_overview_embed,
    build_help_topic_embed,
    build_system_help_embed,
    build_tools_help_embed,
    build_tts_help_embed,
    get_available_help_topics,
    resolve_help_topic_key,
)


def _make_settings(mode: str = "couple") -> BotSettings:
    if mode == "couple":
        return BotSettings(
            env_file=".env",
            bot_instance_name="CoupleBot",
            discord_bot_token="tok",
            gemini_api_key="key",
            target_channel_id=1001,
            enable_japanese_mode=True,
            enable_flashcard_mode=True,
            enable_game_wiki=True,
            enable_board_games=True,
            enable_voice_tts=True,
        )
    if mode == "community":
        return BotSettings(
            env_file=".env.community",
            bot_instance_name="CommunityBot",
            discord_bot_token="tok",
            gemini_api_key="key",
            target_channel_id=1001,
            enable_japanese_mode=False,
            enable_flashcard_mode=False,
            enable_game_wiki=True,
            enable_board_games=True,
            enable_voice_tts=True,
        )
    return BotSettings(
        env_file=".env.starter",
        bot_instance_name="StarterBot",
        discord_bot_token="tok",
        gemini_api_key="key",
        target_channel_id=1001,
        enable_japanese_mode=False,
        enable_flashcard_mode=False,
        enable_game_wiki=False,
        enable_board_games=False,
        enable_voice_tts=False,
    )


def _embed_total_len(embed: discord.Embed) -> int:
    total = len(embed.title or "") + len(embed.description or "")
    if embed.footer and embed.footer.text:
        total += len(embed.footer.text)
    for field in embed.fields:
        total += len(field.name or "") + len(field.value or "")
    return total


class TestHelpEmbedsAndTopics(unittest.TestCase):
    def test_overview_is_slim_and_clean_across_modes(self):
        for mode in ("couple", "community", "starter"):
            settings = _make_settings(mode)
            emb = build_help_overview_embed(settings)
            self.assertLess(_embed_total_len(emb), 1000, f"Overview too long in {mode} mode")
            self.assertTrue(all(not f.inline for f in emb.fields))
            self.assertNotIn("`", emb.footer.text or "")

            combined_text = " ".join(
                [emb.title or "", emb.description or "", emb.footer.text or ""]
                + [f"{f.name} {f.value}" for f in emb.fields]
            )
            for forbidden in ("/admin setup", "/admin models", "/admin reload", "/tts bind"):
                self.assertNotIn(forbidden, combined_text)

    def test_available_topics_by_mode(self):
        couple_keys = [t["key"] for t in get_available_help_topics(_make_settings("couple"))]
        self.assertEqual(
            couple_keys,
            ["overview", "wiki", "game", "tts", "jp", "rpg", "lore", "tools", "tourney", "admin"],
        )

        community_keys = [t["key"] for t in get_available_help_topics(_make_settings("community"))]
        self.assertEqual(
            community_keys,
            ["overview", "wiki", "game", "tts", "rpg", "lore", "tools", "tourney", "admin"],
        )

        starter_keys = [t["key"] for t in get_available_help_topics(_make_settings("starter"))]
        self.assertEqual(
            starter_keys,
            ["overview", "rpg", "lore", "tools", "tourney", "admin"],
        )

    def test_topic_resolution_and_builders(self):
        couple = _make_settings("couple")

        for alias, expected_key in (
            ("game", "game"),
            ("play", "game"),
            ("life", "game"),
            ("80億分之1", "game"),
            ("jp", "jp"),
            ("card", "jp"),
            ("shadow", "jp"),
            ("quiz", "jp"),
            ("tools", "tools"),
            ("todo", "tools"),
            ("remind", "tools"),
            ("feedback", "tools"),
            ("tourney", "tourney"),
            ("比賽", "tourney"),
            ("競賽", "tourney"),
            ("rank", "tourney"),
            ("排行", "tourney"),
            ("admin", "admin"),
            ("system", "admin"),
            ("setup", "admin"),
            ("models", "admin"),
        ):
            key, notice = resolve_help_topic_key(couple, alias)
            self.assertEqual(key, expected_key)
            self.assertIsNone(notice)

        game_emb, game_notice = build_help_topic_embed(couple, "game")
        self.assertIsNone(game_notice)
        self.assertTrue(any("/play" in f.value for f in game_emb.fields))
        self.assertTrue(any("/life" in f.value for f in game_emb.fields))

        jp_emb, jp_notice = build_help_topic_embed(couple, "jp")
        self.assertIsNone(jp_notice)
        self.assertTrue(any("/card decks" in f.value for f in jp_emb.fields))
        self.assertTrue(any("/card shadow" in f.value for f in jp_emb.fields))
        self.assertTrue(any("/card quiz" in f.value for f in jp_emb.fields))

        tools_emb, tools_notice = build_help_topic_embed(couple, "tools")
        self.assertIsNone(tools_notice)
        self.assertTrue(any("/todo" in f.value for f in tools_emb.fields))
        self.assertTrue(any("/remind" in f.value for f in tools_emb.fields))
        self.assertTrue(any("/feedback" in f.value for f in tools_emb.fields))

        tourney_emb, tourney_notice = build_help_topic_embed(couple, "tourney")
        self.assertIsNone(tourney_notice)
        tourney_text = " ".join(f.value for f in tourney_emb.fields)
        for phrase in ("/rank", "4 人"):
            self.assertIn(phrase, tourney_text)
        self.assertNotIn("/tourney start", tourney_text)

        tourney_detail_emb, _ = build_help_topic_embed(couple, "tourney", detailed=True)
        tourney_detail_text = " ".join(f.value for f in tourney_detail_emb.fields)
        self.assertIn("/tourney start", tourney_detail_text)

        admin_emb, admin_notice = build_help_topic_embed(couple, "admin")
        self.assertIsNone(admin_notice)
        admin_text = " ".join(f.value for f in admin_emb.fields)
        for cmd in ("/admin setup", "/admin models", "/admin reload", "/wiki pending", "/tts channel"):
            self.assertIn(cmd, admin_text)

        starter = _make_settings("starter")
        starter_admin_emb, _ = build_help_topic_embed(starter, "admin")
        starter_admin_text = " ".join(f.value for f in starter_admin_emb.fields)
        self.assertIn("/admin setup", starter_admin_text)
        self.assertNotIn("/wiki pending", starter_admin_text)
        self.assertNotIn("/tts channel", starter_admin_text)

        sys_emb = build_system_help_embed()
        self.assertTrue(any("/todo" in f.value for f in sys_emb.fields))
        self.assertTrue(any("/admin setup" in f.value for f in sys_emb.fields))

    def test_disabled_topic_notices(self):
        starter = _make_settings("starter")
        for topic, expected_phrase in (
            ("wiki", "知識庫"),
            ("play", "桌遊"),
            ("tts", "語音朗讀模組"),
            ("card", "日語單字"),
        ):
            emb, notice = build_help_topic_embed(starter, topic)
            self.assertIsNone(emb)
            self.assertIsNotNone(notice)
            self.assertIn(expected_phrase, notice)
            self.assertNotIn("TTS", notice)

    def test_all_topic_embeds_layout_limits_and_consistency(self):
        for mode in ("couple", "community", "starter"):
            settings = _make_settings(mode)
            for topic in get_available_help_topics(settings):
                for detailed in (False, True):
                    emb, notice = build_help_topic_embed(
                        settings, topic["key"], detailed=detailed
                    )
                    tag = f"{mode}/{topic['key']}/detailed={detailed}"
                    self.assertIsNone(notice, f"Unexpected notice for {tag}")
                    self.assertIsNotNone(emb)
                    self.assertLessEqual(len(emb.title or ""), 256)
                    self.assertLessEqual(len(emb.description or ""), 4096)
                    self.assertLessEqual(
                        len(emb.description or ""), 100, f"Description >100 in {tag}"
                    )
                    self.assertLessEqual(len(emb.fields), 25)
                    self.assertLessEqual(_embed_total_len(emb), 6000)
                    self.assertTrue(
                        all(not f.inline for f in emb.fields), f"Inline field in {tag}"
                    )
                    for f in emb.fields:
                        self.assertLessEqual(len(f.name or ""), 256)
                        self.assertLessEqual(len(f.value or ""), 1024)
                    footer_text = emb.footer.text if emb.footer else ""
                    self.assertTrue(bool(footer_text), f"Missing footer in {tag}")
                    self.assertNotIn("`", footer_text, f"Backtick in footer of {tag}")

            admin_emb = build_admin_help_embed(settings)
            self.assertTrue(any("擁有者" in (f.name or "") for f in admin_emb.fields))
            admin_combined = " ".join(
                [admin_emb.title or "", admin_emb.description or "", admin_emb.footer.text or ""]
                + [f"{f.name} {f.value}" for f in admin_emb.fields]
            )
            self.assertNotIn("AUTO_SYNC_SLASH_COMMANDS", admin_combined)
            self.assertNotIn("DISABLE_PREFIX_COMMANDS", admin_combined)

            if settings.enable_voice_tts:
                tts_emb = build_tts_help_embed(settings)
                tts_field_names = [f.name or "" for f in tts_emb.fields]
                self.assertTrue(any("/tts" in n for n in tts_field_names))
                self.assertTrue(any("/voice" in n for n in tts_field_names))
                tts_only_field = next(f for f in tts_emb.fields if "/tts" in (f.name or ""))
                voice_only_field = next(f for f in tts_emb.fields if "/voice" in (f.name or ""))
                self.assertIsNot(tts_only_field, voice_only_field)
                self.assertNotIn("/voice", tts_only_field.value)
                self.assertNotIn("/tts", voice_only_field.value)

            for sys_emb in (build_system_help_embed(), build_system_help_embed(settings)):
                self.assertLessEqual(len(sys_emb.title or ""), 256)
                self.assertLessEqual(len(sys_emb.description or ""), 100)
                self.assertLessEqual(len(sys_emb.fields), 25)
                self.assertLessEqual(_embed_total_len(sys_emb), 6000)
                self.assertTrue(all(not f.inline for f in sys_emb.fields))
                for f in sys_emb.fields:
                    self.assertLessEqual(len(f.name or ""), 256)
                    self.assertLessEqual(len(f.value or ""), 1024)
                sys_footer = sys_emb.footer.text if sys_emb.footer else ""
                self.assertTrue(bool(sys_footer))
                self.assertNotIn("`", sys_footer)

        tools_emb = build_tools_help_embed()
        tools_combined = " ".join(
            [tools_emb.title or "", tools_emb.description or "", tools_emb.footer.text or ""]
            + [f"{f.name} {f.value}" for f in tools_emb.fields]
        )
        self.assertNotIn("上方分類", tools_combined)


class TestHelpViewAndCommand(unittest.IsolatedAsyncioTestCase):
    async def test_help_view_dropdown_home_and_timeout(self):
        settings = _make_settings("couple")
        view = HelpView(settings, bot_name="測試助手", current_topic="overview")

        selects = [c for c in view.children if isinstance(c, discord.ui.Select)]
        buttons = [c for c in view.children if isinstance(c, discord.ui.Button)]
        self.assertEqual(len(selects), 1)
        self.assertEqual(len(buttons), 2)
        self.assertTrue(buttons[0].disabled)
        self.assertTrue(buttons[1].disabled)
        self.assertEqual(buttons[1].label, "📖 展開詳細指令")
        self.assertEqual(
            [o.value for o in selects[0].options],
            [t["key"] for t in get_available_help_topics(settings)],
        )
        self.assertTrue(next(o for o in selects[0].options if o.value == "overview").default)

        # Switch topic via Select callback
        select_interaction = MagicMock()
        select_interaction.data = {"values": ["game"]}
        select_interaction.response = MagicMock()
        select_interaction.response.edit_message = AsyncMock()
        await selects[0].callback(select_interaction)

        self.assertEqual(view.current_topic, "game")
        self.assertFalse(view.detailed)
        edit_kwargs = select_interaction.response.edit_message.call_args.kwargs
        self.assertIn("桌遊", edit_kwargs["embed"].title)
        self.assertIs(edit_kwargs["view"], view)
        updated_buttons = [c for c in view.children if isinstance(c, discord.ui.Button)]
        self.assertFalse(updated_buttons[0].disabled)
        self.assertFalse(updated_buttons[1].disabled)

        # Return to overview via Home button callback
        home_interaction = MagicMock()
        home_interaction.response = MagicMock()
        home_interaction.response.edit_message = AsyncMock()
        await updated_buttons[0].callback(home_interaction)

        self.assertEqual(view.current_topic, "overview")
        self.assertFalse(view.detailed)
        home_kwargs = home_interaction.response.edit_message.call_args.kwargs
        self.assertIn("指令速查表", home_kwargs["embed"].title)
        rebuilt_buttons = [c for c in view.children if isinstance(c, discord.ui.Button)]
        self.assertTrue(rebuilt_buttons[0].disabled)
        self.assertTrue(rebuilt_buttons[1].disabled)

        # Timeout disables all controls and edits bound message
        msg = MagicMock()
        msg.edit = AsyncMock()
        view.message = msg
        await view.on_timeout()
        self.assertTrue(all(c.disabled for c in view.children))
        msg.edit.assert_awaited_once_with(view=view)

    async def test_help_view_concise_and_detailed_toggle_tts(self):
        settings = _make_settings("community")
        view = HelpView(settings, bot_name="測試助手", current_topic="tts", detailed=False)

        concise_embed = view.build_embed()
        concise_text = " ".join(f"{f.name} {f.value}" for f in concise_embed.fields)
        self.assertEqual(len(concise_embed.fields), 2)
        self.assertIn("/voice panel", concise_text)
        self.assertNotIn("/tts channel", concise_text)
        self.assertNotIn("/tts owner", concise_text)

        buttons = [c for c in view.children if isinstance(c, discord.ui.Button)]
        self.assertEqual(len(buttons), 2)
        self.assertEqual(buttons[1].label, "📖 展開詳細指令")
        self.assertFalse(buttons[1].disabled)

        # Expand to detailed
        expand_interaction = MagicMock()
        expand_interaction.response = MagicMock()
        expand_interaction.response.edit_message = AsyncMock()
        await buttons[1].callback(expand_interaction)

        self.assertTrue(view.detailed)
        detailed_embed = expand_interaction.response.edit_message.call_args.kwargs["embed"]
        detailed_text = " ".join(f"{f.name} {f.value}" for f in detailed_embed.fields)
        self.assertIn("/tts channel", detailed_text)
        self.assertIn("/tts owner", detailed_text)

        expanded_buttons = [c for c in view.children if isinstance(c, discord.ui.Button)]
        self.assertEqual(expanded_buttons[1].label, "⚡ 切回精簡常用")

        # Toggle back to concise
        collapse_interaction = MagicMock()
        collapse_interaction.response = MagicMock()
        collapse_interaction.response.edit_message = AsyncMock()
        await expanded_buttons[1].callback(collapse_interaction)

        self.assertFalse(view.detailed)
        collapsed_embed = collapse_interaction.response.edit_message.call_args.kwargs["embed"]
        collapsed_text = " ".join(f"{f.name} {f.value}" for f in collapsed_embed.fields)
        self.assertIn("/voice panel", collapsed_text)
        self.assertNotIn("/tts channel", collapsed_text)
        self.assertNotIn("/tts owner", collapsed_text)

    async def test_help_slash_supports_detailed_flag(self):
        intents = discord.Intents.none()
        bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
        settings = _make_settings("community")
        logger = logging.getLogger("test_help_slash")
        assistant_cog = AssistantCog(bot, settings, logger)
        slash_cog = SlashCog(bot, settings, logger)
        await bot.add_cog(assistant_cog)
        await bot.add_cog(slash_cog)

        try:
            inter = MagicMock()
            inter.guild = None
            inter.channel = SimpleNamespace(id=1001)
            inter.user = SimpleNamespace(
                id=12345,
                display_name="Tester",
                name="Tester",
                guild_permissions=discord.Permissions.none(),
            )
            inter.response = MagicMock()
            inter.response.defer = AsyncMock()
            inter.response.is_done = MagicMock(return_value=False)
            inter.followup = MagicMock()
            inter.followup.send = AsyncMock(return_value=MagicMock())

            await slash_cog.help_slash.callback(slash_cog, inter, topic="tts", detailed=True)
            send_kwargs = inter.followup.send.call_args.kwargs
            self.assertTrue(send_kwargs["view"].detailed)
            emb_text = " ".join(f"{f.name} {f.value}" for f in send_kwargs["embed"].fields)
            self.assertIn("/tts channel", emb_text)
            self.assertIn("/tts owner", emb_text)
        finally:
            await bot.close()

    async def test_assistant_help_command_sends_embed_and_view(self):
        intents = discord.Intents.none()
        bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
        settings = _make_settings("community")
        cog = AssistantCog(bot, settings, logging.getLogger("test_help_ui"))
        await bot.add_cog(cog)

        sent_msg = MagicMock()
        ctx = MagicMock()
        ctx.channel = SimpleNamespace(id=1001)
        ctx.guild = None
        ctx.author = SimpleNamespace(id=12345)
        ctx.send = AsyncMock(return_value=sent_msg)

        await cog.help_command.callback(cog, ctx)
        kwargs = ctx.send.call_args.kwargs
        self.assertIn("embed", kwargs)
        self.assertIsInstance(kwargs["view"], HelpView)
        self.assertEqual(kwargs["view"].current_topic, "overview")
        self.assertIs(kwargs["view"].message, sent_msg)

        # Direct subtopic !help admin
        ctx.send.reset_mock()
        await cog.help_command.callback(cog, ctx, topic="admin")
        admin_kwargs = ctx.send.call_args.kwargs
        self.assertEqual(admin_kwargs["view"].current_topic, "admin")
        self.assertIn("管理員", admin_kwargs["embed"].title)

        # Disabled subtopic !help jp in community mode
        ctx.send.reset_mock()
        await cog.help_command.callback(cog, ctx, topic="jp")
        notice_call = ctx.send.call_args
        self.assertIn("未啟用日語單字與跟讀模組", notice_call.args[0])
        self.assertNotIn("view", notice_call.kwargs)

        await bot.close()


if __name__ == "__main__":
    unittest.main()
