"""Regression tests for Wave 1 TTS reliability, voice revocation fallback, clone submission, and server guards."""

from __future__ import annotations

import ast
import asyncio
import logging
import os
import random
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cogs.slash.tts_and_voice import SlashTtsVoiceMixin
from cogs.tts.pipeline import GuildVoicePipeline, TtsJob
from cogs.tts_cog import TtsCog
from core.config import BotSettings
from engines import assistant_db, tts_engine
from engines.tts.catalog import _shift_wav_pitch_sync
from engines.tts.effects import _render_effect
from engines.tts.f5_client import F5TtsClient, F5VoiceRevokedError


def _make_settings(**overrides) -> BotSettings:
    defaults = dict(
        env_file=".env",
        bot_instance_name="TtsFixTestBot",
        discord_bot_token="tok",
        gemini_api_key="key",
        target_channel_id=1001,
        tts_channel_id=1002,
        general_channel_id=1003,
        enable_japanese_mode=True,
        enable_voice_tts=True,
        enable_user_voice_clone=True,
        tts_api_url="http://127.0.0.1:9880",
        bot_owner_ids=(9000,),
        tts_clone_max_per_user=2,
        tts_clone_max_total=10,
        tts_clone_cooldown_seconds=0,
    )
    defaults.update(overrides)
    return BotSettings(**defaults)


def _make_bot(guild: MagicMock | None = None) -> MagicMock:
    bot = MagicMock()
    bot.user = SimpleNamespace(id=99999, name="Bot")
    bot.voice_clients = []
    bot.loop = asyncio.get_event_loop()
    if guild is not None:
        bot.get_guild.side_effect = lambda gid: guild if gid == guild.id else None
    else:
        bot.get_guild.return_value = None
    bot.get_channel.return_value = None
    return bot


def _make_vc(channel: SimpleNamespace, *, connected: bool = True) -> MagicMock:
    vc = MagicMock()
    vc.channel = channel
    vc.is_connected.return_value = connected
    vc.is_playing.return_value = False
    vc.disconnect = AsyncMock()
    vc.move_to = AsyncMock()
    vc.stop = MagicMock()
    return vc


def _load_infer_preprocessed(fake_sf, fake_torch, fake_pronunciation_model):
    """Compile only _infer_preprocessed from services/tts_server.py without GPU/F5 deps."""
    src_path = ROOT / "services" / "tts_server.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=str(src_path))
    fn_node = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_infer_preprocessed"
    )
    mod = ast.Module(body=[fn_node], type_ignores=[])
    ns = {
        "Any": object,
        "Optional": object,
        "random": random,
        "sys": sys,
        "sf": fake_sf,
        "torch": fake_torch,
        "PronunciationModel": fake_pronunciation_model,
    }
    exec(compile(mod, str(src_path), "exec"), ns)
    return ns["_infer_preprocessed"]


class TestZombieVoiceClientRecovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_dir = assistant_db.DB_DIR
        self.orig_data_dir = assistant_db.DATA_DIR
        assistant_db.DB_DIR = Path(self.tmpdir.name)
        assistant_db.DATA_DIR = Path(self.tmpdir.name)
        assistant_db._initialized_dbs.clear()
        tts_engine._initialized_tts_dbs.clear()
        self.env_patch = patch.dict(os.environ, {"DB_NAME": "test_zombie_vc.db"})
        self.env_patch.start()
        assistant_db.init_db()
        tts_engine.init_tts_tables()
        self.logger = logging.getLogger("test_zombie_vc")

    def tearDown(self):
        self.env_patch.stop()
        assistant_db.DB_DIR = self.orig_db_dir
        assistant_db.DATA_DIR = self.orig_data_dir
        assistant_db._initialized_dbs.clear()
        tts_engine._initialized_tts_dbs.clear()
        self.tmpdir.cleanup()

    def _make_guild_and_channel(self, *, human_count: int = 1):
        voice_states = {100 + i: SimpleNamespace(channel=None) for i in range(human_count)}
        vc_ch = SimpleNamespace(
            id=2001,
            name="一般語音",
            mention="<#2001>",
            voice_states=voice_states,
            members=[],
        )
        vc_ch.connect = AsyncMock()
        guild = MagicMock()
        guild.id = 500
        guild.voice_client = None
        guild.get_channel.side_effect = lambda cid: vc_ch if cid == vc_ch.id else None
        guild.get_member.return_value = None
        return guild, vc_ch

    async def test_raw_vc_none_never_auto_joins(self):
        guild, vc_ch = self._make_guild_and_channel(human_count=1)
        bot = _make_bot(guild)
        cog = TtsCog(bot, _make_settings(), self.logger)
        cog._last_vc_channel_id[guild.id] = vc_ch.id

        res = await cog._ensure_connected_vc(guild)
        self.assertIsNone(res)
        vc_ch.connect.assert_not_awaited()
        await cog.cog_unload()

    async def test_zombie_vc_cleans_up_and_reconnects_when_users_present(self):
        guild, vc_ch = self._make_guild_and_channel(human_count=1)
        zombie_vc = _make_vc(vc_ch, connected=False)
        fresh_vc = _make_vc(vc_ch, connected=True)
        guild.voice_client = zombie_vc

        async def _fake_disconnect(force=False):
            guild.voice_client = None

        async def _fake_connect(timeout=15.0, reconnect=True):
            guild.voice_client = fresh_vc
            return fresh_vc

        zombie_vc.disconnect.side_effect = _fake_disconnect
        vc_ch.connect.side_effect = _fake_connect

        bot = _make_bot(guild)
        cog = TtsCog(bot, _make_settings(), self.logger)
        cog._last_vc_channel_id[guild.id] = vc_ch.id

        with patch.object(GuildVoicePipeline, "ensure_started"):
            recovered = await cog._ensure_connected_vc(guild)

        self.assertIs(recovered, fresh_vc)
        zombie_vc.disconnect.assert_awaited_once_with(force=True)
        vc_ch.connect.assert_awaited_once_with(timeout=15.0, reconnect=True)
        self.assertEqual(cog._last_vc_channel_id[guild.id], vc_ch.id)
        self.assertNotIn(guild.id, cog._intentional_disconnect_guilds)
        await cog.cog_unload()

    async def test_zombie_vc_does_not_reconnect_when_empty(self):
        guild, vc_ch = self._make_guild_and_channel(human_count=0)
        zombie_vc = _make_vc(vc_ch, connected=False)
        guild.voice_client = zombie_vc
        zombie_vc.disconnect.side_effect = lambda force=False: setattr(guild, "voice_client", None)

        bot = _make_bot(guild)
        cog = TtsCog(bot, _make_settings(), self.logger)
        cog._last_vc_channel_id[guild.id] = vc_ch.id

        recovered = await cog._ensure_connected_vc(guild)
        self.assertIsNone(recovered)
        zombie_vc.disconnect.assert_awaited_once_with(force=True)
        vc_ch.connect.assert_not_awaited()
        self.assertNotIn(guild.id, cog._last_vc_channel_id)
        await cog.cog_unload()

    async def test_zombie_vc_does_not_reconnect_after_intentional_disconnect(self):
        guild, vc_ch = self._make_guild_and_channel(human_count=2)
        zombie_vc = _make_vc(vc_ch, connected=False)
        guild.voice_client = zombie_vc
        zombie_vc.disconnect.side_effect = lambda force=False: setattr(guild, "voice_client", None)

        bot = _make_bot(guild)
        cog = TtsCog(bot, _make_settings(), self.logger)
        cog._intentional_disconnect_guilds.add(guild.id)

        recovered = await cog._ensure_connected_vc(guild)
        self.assertIsNone(recovered)
        vc_ch.connect.assert_not_awaited()
        await cog.cog_unload()

    async def test_zombie_vc_reconnect_cooldown_enforced(self):
        guild, vc_ch = self._make_guild_and_channel(human_count=1)
        zombie_vc = _make_vc(vc_ch, connected=False)
        guild.voice_client = zombie_vc
        vc_ch.connect.side_effect = RuntimeError("voice gateway timeout")

        bot = _make_bot(guild)
        cog = TtsCog(bot, _make_settings(), self.logger)
        cog._last_vc_channel_id[guild.id] = vc_ch.id

        first = await cog._ensure_connected_vc(guild)
        self.assertIsNone(first)
        self.assertEqual(vc_ch.connect.await_count, 1)
        self.assertGreater(cog._vc_reconnect_cooldowns[guild.id], time.monotonic())

        # Second attempt during cooldown must NOT call connect again
        second = await cog._ensure_connected_vc(guild)
        self.assertIsNone(second)
        self.assertEqual(vc_ch.connect.await_count, 1)
        await cog.cog_unload()

    async def test_handle_proxy_and_enqueue_ai_trigger_reconnect(self):
        guild, vc_ch = self._make_guild_and_channel(human_count=1)
        zombie_vc = _make_vc(vc_ch, connected=False)
        fresh_vc = _make_vc(vc_ch, connected=True)
        guild.voice_client = zombie_vc

        async def _fake_disconnect(force=False):
            guild.voice_client = None

        async def _fake_connect(timeout=15.0, reconnect=True):
            guild.voice_client = fresh_vc
            return fresh_vc

        zombie_vc.disconnect.side_effect = _fake_disconnect
        vc_ch.connect.side_effect = _fake_connect

        bot = _make_bot(guild)
        cog = TtsCog(bot, _make_settings(), self.logger)
        tts_engine.update_guild_tts_settings(guild.id, allowed_channels=[vc_ch.id], ai_read_jp=True)

        msg = SimpleNamespace(
            author=SimpleNamespace(bot=False, id=100, display_name="Alice", voice=SimpleNamespace(channel=vc_ch)),
            guild=guild,
            channel=vc_ch,
            clean_content="測試重連代說",
            content="測試重連代說",
        )
        with patch.object(GuildVoicePipeline, "ensure_started"):
            ok = await cog.handle_proxy_message(msg)
        self.assertTrue(ok)
        self.assertEqual(vc_ch.connect.await_count, 1)

        # Simulate zombie again for enqueue_ai_speech
        guild.voice_client = zombie_vc
        vc_ch.connect.reset_mock()
        zombie_vc.disconnect.reset_mock()
        with patch.object(GuildVoicePipeline, "ensure_started"):
            ok_ai = await cog.enqueue_ai_speech(guild, "こんにちは", is_japanese=True, channel=vc_ch)
        self.assertTrue(ok_ai)
        self.assertEqual(vc_ch.connect.await_count, 1)
        await cog.cog_unload()

    async def test_leave_and_auto_empty_mark_intentional_disconnect(self):
        guild, vc_ch = self._make_guild_and_channel(human_count=1)
        live_vc = _make_vc(vc_ch, connected=True)
        guild.voice_client = live_vc

        bot = _make_bot(guild)
        cog = TtsCog(bot, _make_settings(), self.logger)
        cog._last_vc_channel_id[guild.id] = vc_ch.id

        ctx = MagicMock()
        ctx.guild = guild
        ctx.author = SimpleNamespace(
            id=9000,
            display_name="Owner",
            guild_permissions=SimpleNamespace(administrator=True, manage_guild=True, manage_channels=True),
            voice=SimpleNamespace(channel=vc_ch),
        )
        ctx.send = AsyncMock()

        await cog.leave_command.callback(cog, ctx)
        self.assertIn(guild.id, cog._intentional_disconnect_guilds)
        self.assertNotIn(guild.id, cog._last_vc_channel_id)

        # Reset and verify empty VC auto-disconnect also sets intentional disconnect
        cog._intentional_disconnect_guilds.clear()
        cog._last_vc_channel_id[guild.id] = vc_ch.id
        vc_ch.voice_states.clear()
        member = SimpleNamespace(id=100, guild=guild)
        await cog.on_voice_state_update(
            member,
            SimpleNamespace(channel=vc_ch),
            SimpleNamespace(channel=None),
        )
        self.assertIn(guild.id, cog._intentional_disconnect_guilds)
        self.assertNotIn(guild.id, cog._last_vc_channel_id)
        await cog.cog_unload()


class TestF5RevokedGracefulFallback(unittest.IsolatedAsyncioTestCase):
    async def test_f5_voice_revoked_error_is_permission_error_subclass(self):
        self.assertTrue(issubclass(F5VoiceRevokedError, PermissionError))
        client = F5TtsClient("http://test.invalid")
        client._f5_request = AsyncMock(return_value=(200, {"voices": []}))
        with self.assertRaises(F5VoiceRevokedError):
            await client.voice_revision("u_1_s1", 1)

    async def test_pipeline_falls_back_to_safe_edge_voice_on_revoked_f5(self):
        bot = MagicMock()
        vc_ch = SimpleNamespace(id=3001, name="vc")
        vc = _make_vc(vc_ch, connected=True)
        guild = MagicMock()
        guild.id = 777
        guild.voice_client = vc
        bot.get_guild.return_value = guild
        bot.voice_clients = []

        calls: list[str] = []

        async def _fake_synth(text, voice_id, **kwargs):
            calls.append(voice_id)
            if voice_id.startswith("f5:"):
                raise F5VoiceRevokedError("此聲線已移除或無權使用")
            return b"edge-audio", "mp3", False

        synth = MagicMock()
        synth.default_voice = "f5:broken_default"
        synth.synthesize = AsyncMock(side_effect=_fake_synth)

        pipeline = GuildVoicePipeline(
            bot=bot,
            guild_id=guild.id,
            synthesizer=synth,
            volume_boost=1.0,
            logger=logging.getLogger("test_pipeline_fb"),
        )
        long_text = "這是第一段很長的測試語音內容用來確認會被切成多段播放。" * 3
        pipeline._synth_task = asyncio.create_task(pipeline._synth_loop())
        await pipeline.text_queue.put(
            TtsJob(
                text=long_text,
                voice_id="f5:u_1_s1",
                user_id=1,
                fallback_voice="f5:also_f5",
                label="Alice",
            )
        )
        await pipeline.text_queue.put(None)
        await pipeline._synth_task

        queued_items = []
        while not pipeline.play_queue.empty():
            item = pipeline.play_queue.get_nowait()
            queued_items.append(item)
            path, delete_after, _, _ = item
            if delete_after and path.exists():
                path.unlink(missing_ok=True)

        self.assertGreaterEqual(len(queued_items), 2)
        # First chunk hit F5 once, then fell back to DEFAULT_EDGE_VOICE; subsequent chunks went straight to Edge!
        self.assertEqual(calls[0], "f5:u_1_s1")
        self.assertTrue(all(v == tts_engine.DEFAULT_EDGE_VOICE for v in calls[1:]))


class TestTtsStatusAndCloneSubmissionAndGuards(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_dir = assistant_db.DB_DIR
        self.orig_data_dir = assistant_db.DATA_DIR
        assistant_db.DB_DIR = Path(self.tmpdir.name)
        assistant_db.DATA_DIR = Path(self.tmpdir.name)
        assistant_db._initialized_dbs.clear()
        tts_engine._initialized_tts_dbs.clear()
        self.env_patch = patch.dict(os.environ, {"DB_NAME": "test_tts_misc.db"})
        self.env_patch.start()
        assistant_db.init_db()
        tts_engine.init_tts_tables()
        self.logger = logging.getLogger("test_tts_misc")

    def tearDown(self):
        self.env_patch.stop()
        assistant_db.DB_DIR = self.orig_db_dir
        assistant_db.DATA_DIR = self.orig_data_dir
        assistant_db._initialized_dbs.clear()
        tts_engine._initialized_tts_dbs.clear()
        self.tmpdir.cleanup()

    async def test_tts_status_jp_wording_when_jp_channel_bound(self):
        guild = MagicMock()
        guild.id = 600
        guild.voice_client = None
        guild.get_channel.return_value = None
        guild.get_channel_or_thread.return_value = None
        guild.channels = []
        bot = _make_bot(guild)
        settings = _make_settings(enable_japanese_mode=True, target_channel_id=1001, tts_channel_id=1002)
        cog = TtsCog(bot, settings, self.logger)
        cog.synthesizer.fetch_f5_voices = AsyncMock(return_value=[])
        cog.synthesizer.check_f5_health = AsyncMock(return_value=None)

        ctx = MagicMock()
        ctx.guild = guild
        ctx.channel = SimpleNamespace(id=1001, name="jp-chat", guild=guild)
        ctx.author = SimpleNamespace(
            id=1234,
            display_name="User",
            guild_permissions=SimpleNamespace(administrator=False, manage_guild=False, manage_channels=False),
            voice=None,
        )
        ctx.send = AsyncMock()

        # Case 1: ai_read_jp=False, JP channel IS in allowed_channels
        tts_engine.update_guild_tts_settings(guild.id, ai_read_jp=False, allowed_channels=[1002])
        await cog._handle_tts_status(ctx)
        embed = ctx.send.await_args.kwargs["embed"]
        policy_field = next(f for f in embed.fields if "伺服器策略" in f.name)
        self.assertIn("AI 日語朗讀：**僅限綁定對象頻道**", policy_field.value)

        # Case 2: ai_read_jp=False, allowed_channels does NOT contain JP channels
        ctx.send.reset_mock()
        tts_engine.update_guild_tts_settings(guild.id, ai_read_jp=False, allowed_channels=[9999])
        await cog._handle_tts_status(ctx)
        embed2 = ctx.send.await_args.kwargs["embed"]
        policy_field2 = next(f for f in embed2.fields if "伺服器策略" in f.name)
        self.assertIn("AI 日語朗讀：**關閉**", policy_field2.value)
        await cog.cog_unload()

    async def test_slash_clone_submit_structured_preserves_leading_tokens_and_pipe(self):
        guild = MagicMock()
        guild.id = 601
        bot = _make_bot(guild)
        cog = TtsCog(bot, _make_settings(), self.logger)
        cog._submit_clone_auto = AsyncMock()

        fake_att = SimpleNamespace(
            filename="sample.wav",
            size=1024,
            read=AsyncMock(return_value=b"RIFFdummy"),
        )
        ctx = MagicMock()
        ctx.guild = guild
        ctx.channel = SimpleNamespace(id=1001)
        ctx.author = SimpleNamespace(id=42, display_name="Tester")
        ctx.message = SimpleNamespace(attachments=[fake_att])
        ctx.send = AsyncMock()

        # Test direct SlashTtsVoiceMixin runner dispatch into _handle_voiceclone_structured
        mixin = SlashTtsVoiceMixin()
        mixin._run_cog_command = AsyncMock()

        await mixin.voice_clone_submit.callback(
            mixin,
            MagicMock(),
            audio=fake_att,
            transcript="1 public hello | world",
            name="我的聲線",
            slot=None,
            request_public=False,
        )
        runner = mixin._run_cog_command.await_args.kwargs["runner"]
        with patch.object(
            tts_engine, "sanitize_clone_audio_bytes", new=AsyncMock(return_value=(b"wav", 5.0))
        ):
            await runner(cog, ctx)

        cog._submit_clone_auto.assert_awaited_once()
        kwargs = cog._submit_clone_auto.await_args.kwargs
        self.assertEqual(kwargs["clean_prompt"], "1 public hello world")
        self.assertEqual(kwargs["voice_name"], "我的聲線")
        self.assertFalse(kwargs["request_public"])
        self.assertEqual(kwargs["slot"], 1)
        await cog.cog_unload()

    async def test_read_local_clone_wav_respects_f5_tts_data_dir(self):
        bot = _make_bot()
        cog = TtsCog(bot, _make_settings(), self.logger)
        cog._notify_owners_clone_auto_audit = AsyncMock()

        f5_dir = Path(self.tmpdir.name) / "external_f5_data"
        clones_dir = f5_dir / "user_clones"
        clones_dir.mkdir(parents=True, exist_ok=True)
        wav_file = clones_dir / "u_42_s1.wav"
        wav_file.write_bytes(b"EXTERNAL_WAV_DATA")

        tts_engine.upsert_user_clone(
            voice_id="u_42_s1",
            user_id=42,
            slot=1,
            voice_name="外部聲線",
            prompt_text="大家好我是測試聲線",
            is_public=False,
            approved_by=42,
        )
        ctx = MagicMock()
        ctx.author = SimpleNamespace(id=42, display_name="Tester")
        ctx.send = AsyncMock()

        with patch.dict(os.environ, {"F5_TTS_DATA_DIR": str(f5_dir)}):
            await cog._handle_clone_request_public(ctx, "1")

        cog._notify_owners_clone_auto_audit.assert_awaited_once()
        self.assertEqual(
            cog._notify_owners_clone_auto_audit.await_args.kwargs["wav_bytes"],
            b"EXTERNAL_WAV_DATA",
        )
        await cog.cog_unload()

    def test_ffmpeg_helpers_pass_creationflags(self):
        expected_flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        fake_proc = SimpleNamespace(returncode=0, stdout=b"\x00\x00" * 100, stderr=b"")

        with patch("engines.tts.effects.subprocess.run", return_value=fake_proc) as run_fx:
            _render_effect(b"wav", "wav", "[0:a:0]anull[out]", time.monotonic() + 5.0)
            self.assertEqual(run_fx.call_args.kwargs.get("creationflags"), expected_flag)

        import io
        import wave

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(b"\x00\x00" * 100)

        with patch("engines.tts.catalog.subprocess.run", return_value=fake_proc) as run_cat:
            _shift_wav_pitch_sync(buf.getvalue(), 10)
            self.assertEqual(run_cat.call_args.kwargs.get("creationflags"), expected_flag)

    def test_infer_preprocessed_guards(self):
        observed: dict[str, object] = {}

        fake_utils_infer = types.ModuleType("f5_tts.infer.utils_infer")
        fake_utils_infer.preprocess_ref_audio_text = lambda ref_file, ref_text, show_info=None: (
            ref_file,
            observed["prompt"],
        )

        def _chunk_text(text, max_chars=0):
            observed["max_chars"] = max_chars
            return [text]

        fake_utils_infer.chunk_text = _chunk_text
        fake_utils_infer.convert_char_to_pinyin = lambda x: x
        fake_utils_infer.infer_batch_process = lambda *args, **kwargs: iter([("ok", 24000, None)])

        fake_model_utils = types.ModuleType("f5_tts.model.utils")
        fake_model_utils.seed_everything = lambda seed: None

        f5_pkg = types.ModuleType("f5_tts")
        f5_infer = types.ModuleType("f5_tts.infer")
        f5_model = types.ModuleType("f5_tts.model")

        class _FakeTensor:
            def __init__(self, frames: int):
                self.shape = (1, frames)

            @property
            def T(self):
                return self

            def copy(self):
                return self

        class _FakeSf:
            frames = 0
            sr = 24000

            @classmethod
            def read(cls, audio_file, dtype="float32", always_2d=True):
                return _FakeTensor(cls.frames), cls.sr

        class _FakeTorch:
            @staticmethod
            def from_numpy(arr):
                return arr

        class _FakePronModel:
            def __init__(self, model, prefix, chunks, conv):
                observed["prefix"] = prefix

        infer_fn = _load_infer_preprocessed(_FakeSf, _FakeTorch, _FakePronModel)
        engine = SimpleNamespace(ema_model=object(), vocoder=object(), mel_spec_type="vocos", device="cpu")
        base_params = dict(
            seed=42,
            ref_file="ref.wav",
            ref_text="hi",
            show_info=lambda *a, **k: None,
            gen_text="測試",
            progress=None,
            nfe_step=16,
            speed=1.0,
        )

        with patch.dict(
            sys.modules,
            {
                "f5_tts": f5_pkg,
                "f5_tts.infer": f5_infer,
                "f5_tts.infer.utils_infer": fake_utils_infer,
                "f5_tts.model": f5_model,
                "f5_tts.model.utils": fake_model_utils,
            },
        ):
            # Case 1: seconds == 0 must raise ValueError
            _FakeSf.frames = 0
            observed["prompt"] = "hello"
            with self.assertRaises(ValueError):
                infer_fn(engine, use_tw=True, repeat_seconds=None, **base_params)

            # Case 2: seconds >= 22 must still produce positive max_bytes >= 24
            _FakeSf.frames = 25 * 24000
            observed["prompt"] = "hello"
            res = infer_fn(engine, use_tw=True, repeat_seconds=None, **base_params)
            self.assertEqual(res[0], "ok")
            self.assertGreaterEqual(observed["max_chars"], 24)
            self.assertEqual(observed["prefix"], "hello ")

            # Case 3: empty prompt with use_tw=True must not raise IndexError
            _FakeSf.frames = 5 * 24000
            observed["prompt"] = ""
            res2 = infer_fn(engine, use_tw=True, repeat_seconds=None, **base_params)
            self.assertEqual(res2[0], "ok")
            self.assertEqual(observed["prefix"], "")
            self.assertGreaterEqual(observed["max_chars"], 24)


if __name__ == "__main__":
    unittest.main()
