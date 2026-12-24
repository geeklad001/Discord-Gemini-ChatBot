"""Verify Discord command registration and compatibility with cached choices."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from cogs.slash.tts_and_voice import SlashTtsVoiceMixin


class VoicePanelCommandTests(unittest.IsolatedAsyncioTestCase):
    def test_speed_and_pitch_are_only_available_in_the_panels(self):
        voice = SlashTtsVoiceMixin.voice
        self.assertIsNotNone(voice.get_command("panel"))
        self.assertIsNone(voice.get_command("rate"))
        self.assertIsNone(voice.get_command("pitch"))

        bot_voice = voice.get_command("bot")
        action = next(param for param in bot_voice.parameters if param.name == "action")
        self.assertEqual({choice.value for choice in action.choices}, {"panel", "list", "reset", "set"})

    async def test_cached_bot_speed_and_pitch_choices_open_the_panel(self):
        voice_cog = SimpleNamespace(botvoice_command=SimpleNamespace(callback=AsyncMock()))
        context = object()

        async def run_command(interaction, cog_name, *, ephemeral, runner):
            await runner(voice_cog, context)

        slash_cog = SimpleNamespace(_run_cog_command=run_command)
        command = SlashTtsVoiceMixin.voice.get_command("bot")
        for mode, action, expected in (("general", "rate", None), ("jp", "pitch", "jp")):
            with self.subTest(mode=mode, action=action):
                await command.callback(slash_cog, object(), mode=mode, action=action, value="20")
                voice_cog.botvoice_command.callback.assert_awaited_with(voice_cog, context, arg=expected)
                await command.callback(slash_cog, object(), mode=mode, action="set", value=f"{action} 20")
                voice_cog.botvoice_command.callback.assert_awaited_with(voice_cog, context, arg=expected)
