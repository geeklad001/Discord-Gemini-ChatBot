"""Exercise effect routing, clone revocation and profile migration without live services."""

import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from engines import assistant_db
from engines.tts import storage
from engines.tts.synthesizer import HybridTtsSynthesizer


class VoiceMigrationTest(unittest.TestCase):
    def test_legacy_migration_and_profiles(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(assistant_db, "DB_DIR", Path(folder)):
            with patch.dict("os.environ", DB_NAME="legacy.db"):
                con = sqlite3.connect(assistant_db.get_db_path())
                try:
                    con.executescript("""
                        CREATE TABLE tts_user_prefs(user_id INTEGER PRIMARY KEY, voice_id TEXT, rate_pct INTEGER,
                            pitch_hz INTEGER, proxy_muted INTEGER, updated_at TEXT);
                        INSERT INTO tts_user_prefs VALUES(7,'f5:private',5,-3,1,'old');
                        CREATE TABLE tts_guild_settings(guild_id INTEGER PRIMARY KEY, proxy_enabled INTEGER,
                            ai_read_jp INTEGER, ai_read_general INTEGER, allowed_channels TEXT, ignored_channels TEXT,
                            updated_at TEXT);
                        INSERT INTO tts_guild_settings VALUES(8,1,1,0,'[]','[]','old');
                    """)
                finally:
                    con.close()
                pref = storage.get_user_voice_pref(7)
                self.assertEqual(
                    (pref["effect"], pref["effect_strength"], pref["voice_id"]), ("none", 100, "f5:private")
                )
                storage.set_user_voice_pref(7, effect="radio", effect_strength=37)
                pref = storage.set_user_voice_pref(7, voice_id="f5:other")
                self.assertTrue(pref["proxy_muted"])
                self.assertEqual(
                    (pref["effect"], pref["effect_strength"], pref["rate_pct"], pref["pitch_hz"]), ("radio", 37, 5, -3)
                )
                storage.update_guild_tts_settings(
                    8, ai_effect="robot", ai_effect_strength=58, ai_jp_effect="ghost", ai_jp_effect_strength=0
                )
                cfg = storage.update_guild_tts_settings(8, proxy_enabled=False)
                self.assertEqual((cfg["ai_effect"], cfg["ai_effect_strength"]), ("robot", 58))
                cfg = storage.reset_guild_ai_voice(8, target="general")
                self.assertEqual(
                    (cfg["ai_effect"], cfg["ai_jp_effect"], cfg["ai_jp_effect_strength"]), ("none", "ghost", 0)
                )
            with patch.dict("os.environ", DB_NAME="other.db"):
                self.assertEqual(storage.get_user_voice_pref(7)["effect"], "none")
                self.assertEqual(storage.get_guild_tts_settings(8)["ai_jp_effect"], "none")


class EffectIntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_revision_recheck_and_cache_boundaries(self):
        synth = HybridTtsSynthesizer("http://test.invalid")
        entry = dict(id="private", public=False, revision="one")

        async def request(method, path, **kwargs):
            self.assertEqual(method, "GET")
            self.assertEqual(path, "/voices")
            return 200, dict(voices=[entry] if kwargs["params"] == {"user_id": "7"} else [])

        synth.f5_client._f5_request = AsyncMock(side_effect=request)
        synth.synthesize_f5 = AsyncMock(return_value=(b"dry", "wav"))
        synth.synthesize_edge = AsyncMock()

        async def speak(uid=7, strength=55):
            return await synth.synthesize("垃圾車", "f5:private", user_id=uid, effect="radio", effect_strength=strength)

        with patch("engines.tts.synthesizer.apply_effect", new=AsyncMock(return_value=(b"wet", "wav"))) as fx:
            for _ in range(2):
                self.assertEqual(await speak(), (b"wet", "wav", False))
            fx.assert_awaited_once_with(b"dry", "wav", "radio", 55)
            self.assertEqual((await speak(strength=0))[0], b"dry")
            await speak(strength=30)
            self.assertEqual(fx.await_count, 2)
            synth.synthesize_f5.assert_awaited_once()
            entry.update(revision="two")
            await speak()
            self.assertEqual(synth.synthesize_f5.await_count, 2)
            entry.clear()
            for uid in (7, 8, None):
                with self.assertRaises(PermissionError):
                    await speak(uid)
            synth.synthesize_edge.assert_not_awaited()

    async def test_fallback_retry_and_parallel_isolation(self):
        synth = HybridTtsSynthesizer()
        synth.synthesize_f5 = AsyncMock(side_effect=ConnectionError())
        synth.synthesize_edge = AsyncMock(return_value=(b"original", "mp3"))

        async def fx(audio, ext, name, strength):
            await asyncio.sleep(0)
            if name == "robot":
                raise RuntimeError()
            return name.encode(), "wav"

        with (
            patch("engines.tts.synthesizer.apply_effect", side_effect=fx),
            self.assertLogs("DiscordGeminiBot.tts", level="WARNING"),
        ):
            self.assertEqual(await synth.synthesize("測試", "f5:demo", effect="radio"), (b"radio", "wav", True))
            names = ["radio", "ghost", "robot"]
            result = await asyncio.gather(*(synth.synthesize("測試", synth.default_voice, effect=x) for x in names))
            self.assertEqual([r[0] for r in result], [b"radio", b"ghost", b"original"])
        with patch("engines.tts.synthesizer.apply_effect", new=AsyncMock(return_value=(b"retry", "wav"))):
            self.assertEqual((await synth.synthesize("測試", synth.default_voice, effect="robot"))[0], b"retry")

    async def test_client_requests_relative_speed(self):
        synth = HybridTtsSynthesizer("http://test.invalid")
        request = AsyncMock(return_value=(200, b"wav"))
        synth.f5_client._f5_request = request
        await synth.synthesize_f5("測試", "V2", rate_pct=10)
        fields = {m["name"]: v for m, _, v in request.await_args.kwargs["data"]._fields}
        self.assertNotIn("speed", fields)
        self.assertEqual(fields["speed_multiplier"], "1.1")
