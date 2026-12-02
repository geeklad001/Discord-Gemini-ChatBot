"""Unit and async UI tests for slim !help embeds, topic resolution, HelpView, and AssistantCog.help_command."""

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
from core.config import BotSettings
from core.help_embeds import (
    build_help_overview_embed,
    build_help_topic_embed,
    build_system_help_embed,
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
            self.assertTrue(all(f.inline for f in emb.fields))

            combined_text = " ".join(
                [emb.title or "", emb.description or "", emb.footer.text or ""]
                + [f"{f.name} {f.value}" for f in emb.fields]
            )
            for forbidden in ("!setup", "!models", "!reload", "!tts bind"):
                self.assertNotIn(forbidden, combined_text)

    def test_available_topics_by_mode(self):
        couple_keys = [t["key"] for t in get_available_help_topics(_make_settings("couple"))]
        self.assertEqual(
            couple_keys,
            ["overview", "wiki", "game", "tts", "jp", "rpg", "lore", "tools", "admin"],
        )

        community_keys = [t["key"] for t in get_available_help_topics(_make_settings("community"))]
        self.assertEqual(
            community_keys,
            ["overview", "wiki", "game", "tts", "rpg", "lore", "tools", "admin"],
        )

        starter_keys = [t["key"] for t in get_available_help_topics(_make_settings("starter"))]
        self.assertEqual(
            starter_keys,
            ["overview", "rpg", "lore", "tools", "admin"],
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
        self.assertTrue(any("!play" in f.value for f in game_emb.fields))
        self.assertTrue(any("!life" in f.value for f in game_emb.fields))

        jp_emb, jp_notice = build_help_topic_embed(couple, "jp")
        self.assertIsNone(jp_notice)
        self.assertTrue(any("!card decks" in f.value for f in jp_emb.fields))
        self.assertTrue(any("!shadow" in f.value for f in jp_emb.fields))
        self.assertTrue(any("!quiz" in f.value for f in jp_emb.fields))

        tools_emb, tools_notice = build_help_topic_embed(couple, "tools")
        self.assertIsNone(tools_notice)
        self.assertTrue(any("!todo" in f.value for f in tools_emb.fields))
        self.assertTrue(any("!remind" in f.value for f in tools_emb.fields))
        self.assertTrue(any("!feedback" in f.value for f in tools_emb.fields))

        admin_emb, admin_notice = build_help_topic_embed(couple, "admin")
        self.assertIsNone(admin_notice)
        admin_text = " ".join(f.value for f in admin_emb.fields)
        for cmd in ("!setup", "!models", "!reload", "!wiki pending", "!tts channel"):
            self.assertIn(cmd, admin_text)

        starter = _make_settings("starter")
        starter_admin_emb, _ = build_help_topic_embed(starter, "admin")
        starter_admin_text = " ".join(f.value for f in starter_admin_emb.fields)
        self.assertIn("!setup", starter_admin_text)
        self.assertNotIn("!wiki pending", starter_admin_text)
        self.assertNotIn("!tts channel", starter_admin_text)

        sys_emb = build_system_help_embed()
        self.assertTrue(any("!todo" in f.value for f in sys_emb.fields))
        self.assertTrue(any("!setup" in f.value for f in sys_emb.fields))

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


class TestHelpViewAndCommand(unittest.IsolatedAsyncioTestCase):
    async def test_help_view_dropdown_home_and_timeout(self):
        settings = _make_settings("couple")
        view = HelpView(settings, bot_name="測試助手", current_topic="overview")

        selects = [c for c in view.children if isinstance(c, discord.ui.Select)]
        buttons = [c for c in view.children if isinstance(c, discord.ui.Button)]
        self.assertEqual(len(selects), 1)
        self.assertEqual(len(buttons), 1)
        self.assertTrue(buttons[0].disabled)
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
        edit_kwargs = select_interaction.response.edit_message.call_args.kwargs
        self.assertIn("桌遊", edit_kwargs["embed"].title)
        self.assertIs(edit_kwargs["view"], view)
        updated_buttons = [c for c in view.children if isinstance(c, discord.ui.Button)]
        self.assertFalse(updated_buttons[0].disabled)

        # Return to overview via Home button callback
        home_interaction = MagicMock()
        home_interaction.response = MagicMock()
        home_interaction.response.edit_message = AsyncMock()
        await updated_buttons[0].callback(home_interaction)

        self.assertEqual(view.current_topic, "overview")
        home_kwargs = home_interaction.response.edit_message.call_args.kwargs
        self.assertIn("指令速查表", home_kwargs["embed"].title)
        rebuilt_buttons = [c for c in view.children if isinstance(c, discord.ui.Button)]
        self.assertTrue(rebuilt_buttons[0].disabled)

        # Timeout disables all controls and edits bound message
        msg = MagicMock()
        msg.edit = AsyncMock()
        view.message = msg
        await view.on_timeout()
        self.assertTrue(all(c.disabled for c in view.children))
        msg.edit.assert_awaited_once_with(view=view)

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
