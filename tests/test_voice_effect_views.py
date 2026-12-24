import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from cogs.tts.views import BotVoiceSelectView, VoiceAdjustModal, VoiceSelectView


class VoiceEffectViewsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cog = MagicMock()
        self.cog.settings = SimpleNamespace(
            tts_default_voice="edge:zh-TW-HsiaoChenNeural",
            tts_jp_voice="edge:ja-JP-NanamiNeural",
            enable_japanese_mode=True,
            enable_user_voice_clone=False,
        )
        self.cog._update_guild_settings = AsyncMock()
        self.interaction = MagicMock()
        self.interaction.response.edit_message = AsyncMock()
        self.interaction.response.send_message = AsyncMock()
        self.interaction.user.display_name = "tester"
        self.interaction.guild.id = 5

    async def test_shared_effects_keep_the_selected_voice(self):
        pref = dict(voice_id="edge:zh-TW-HsiaoChenNeural", rate_pct=0, pitch_hz=0, proxy_muted=False)
        view = VoiceSelectView(self.cog, 1, pref, [])
        for key, label in (("resonance", "低音共鳴"), ("harmony", "空靈和聲"), ("metallic", "金屬顫音")):
            select = next(item for item in view.children if item.row == 3)
            self.assertIn((key, label), [(option.value, option.label) for option in select.options])
            self.interaction.data = {"values": [key]}
            await select.callback(self.interaction)
            self.assertEqual(view.pref["effect"], key)
            self.assertEqual(view.pref["voice_id"], pref["voice_id"])

    async def test_personal_changes_are_pending_previewed_and_saved(self):
        pref = dict(voice_id="edge:zh-TW-HsiaoChenNeural", rate_pct=0, pitch_hz=0, proxy_muted=False)
        clone = [{"id": "f5:private", "name": "Private", "public": False}]
        view = VoiceSelectView(self.cog, 1, pref, clone)
        with (
            patch("cogs.tts.views.tts_engine.set_user_voice_pref") as save,
            patch("cogs.tts.views.send_voice_preview", new_callable=AsyncMock) as preview,
        ):
            await view._apply_voice_choice(self.interaction, "f5:private")
            view.pref.update(effect="radio", effect_strength=45)
            await view.on_preview(self.interaction)
            save.assert_not_called()
            self.assertEqual(preview.await_args.kwargs["user_id"], 1)
            self.assertEqual(preview.await_args.kwargs["effect_strength"], 45)
            await view.on_save(self.interaction)
            self.assertEqual(save.call_args.kwargs["effect"], "radio")
        self.assertEqual(pref["voice_id"], "edge:zh-TW-HsiaoChenNeural")
        self.assertLessEqual(len(view.children), 25)

    async def test_guild_preview_is_public_and_cancel_does_not_save(self):
        cfg = dict(
            ai_voice_id="edge:zh-TW-HsiaoChenNeural",
            ai_rate_pct=0,
            ai_pitch_hz=0,
            ai_read_general=True,
            allowed_channels=[],
            ai_jp_voice_id="edge:ja-JP-NanamiNeural",
            ai_jp_rate_pct=0,
            ai_jp_pitch_hz=0,
            ai_read_jp=True,
        )
        view = BotVoiceSelectView(self.cog, 1, 5, cfg, [], bot_name="Bot")
        view.g_cfg.update(ai_effect="radio", ai_effect_strength=25)
        with patch("cogs.tts.views.send_voice_preview", new_callable=AsyncMock) as preview:
            await view.on_preview(self.interaction)
            self.assertIsNone(preview.await_args.kwargs["user_id"])
            self.assertEqual(preview.await_args.kwargs["effect"], "radio")
        await view.on_cancel(self.interaction)
        self.cog._update_guild_settings.assert_not_awaited()

    async def test_personal_pagination_and_guild_scope(self):
        pref = dict(voice_id="edge:zh-TW-HsiaoChenNeural", rate_pct=0, pitch_hz=0, proxy_muted=False)
        voices = [dict(id=f"f5:{i}", name=str(i), public=i != 29) for i in range(30)]
        view = VoiceSelectView(self.cog, 1, pref, voices)

        def options():
            return [o.value for c in view.children if c.row == 1 for o in c.options]

        first = options()
        self.assertEqual(len(first), 25)
        self.assertIn("f5:29", first)
        button = next(c for c in view.children if "下一頁" in getattr(c, "label", ""))
        await button.callback(self.interaction)
        self.assertEqual(set(first + options()), {v["id"] for v in voices})

    async def test_guild_save_and_reset_do_not_overwrite_other_mode(self):
        cfg = dict(
            ai_voice_id="edge:zh-TW-HsiaoChenNeural",
            ai_rate_pct=0,
            ai_pitch_hz=0,
            ai_read_general=True,
            allowed_channels=[],
            ai_jp_voice_id="edge:ja-JP-NanamiNeural",
            ai_jp_rate_pct=0,
            ai_jp_pitch_hz=0,
            ai_read_jp=True,
        )
        view = BotVoiceSelectView(self.cog, 1, 5, cfg, [], bot_name="Bot")
        await view.on_reset(self.interaction)
        view.g_cfg.update(ai_effect="radio", ai_effect_strength=25)
        await view.on_save(self.interaction)
        self.cog._update_guild_settings.assert_awaited_once_with(
            5, ai_voice_id="", ai_effect="radio", ai_effect_strength=25
        )

    async def test_older_panel_saves_only_edits_unless_reset(self):
        pref = dict(voice_id="f5:20", rate_pct=5, pitch_hz=0, proxy_muted=False)
        with patch("cogs.tts.views.tts_engine.set_user_voice_pref") as save:
            view = VoiceSelectView(self.cog, 1, pref, [])
            view.pref["effect"] = "radio"
            await view.on_save(self.interaction)
            save.assert_called_once_with(1, default_voice=self.cog.settings.tts_default_voice, effect="radio")
            view = VoiceSelectView(self.cog, 1, pref, [])
            await view.on_reset(self.interaction)
            await view.on_save(self.interaction)
            self.assertEqual(save.call_args.kwargs["rate_pct"], 0)
            self.assertEqual(save.call_args.kwargs["effect"], "none")

    async def test_adjust_modal_keeps_rate_pitch_and_strength_pending_until_save(self):
        pref = dict(voice_id="f5:20", rate_pct=5, pitch_hz=0, proxy_muted=False)
        view = VoiceSelectView(self.cog, 1, pref, [])
        view.interaction_check = AsyncMock(return_value=True)
        modal = VoiceAdjustModal(view)
        self.assertEqual(modal.rate.default, "5")
        with patch("cogs.tts.views.tts_engine.set_user_voice_pref") as save:
            modal.rate, modal.pitch, modal.strength = "-15", "+8", "65"
            await modal.on_submit(self.interaction)
            save.assert_not_called()
            self.assertEqual(view.pref["rate_pct"], -15)
            self.assertEqual(view.pref["pitch_hz"], 8)
            await view.on_save(self.interaction)
            save.assert_called_once_with(
                1, default_voice=self.cog.settings.tts_default_voice, rate_pct=-15, pitch_hz=8, effect_strength=65
            )
