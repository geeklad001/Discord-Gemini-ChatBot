"""F5 studio admission and voice access checks. Never load an inference model."""

import asyncio
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class StudioApiTests(unittest.TestCase):
    def test_f5_studio(self):
        python = ROOT / ".venv_tts" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not python.is_file():
            self.skipTest("F5 service environment unavailable")
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run(
                [str(python), "-m", "unittest", "tests.test_f5_studio.ServiceTests"],
                cwd=ROOT, timeout=90, capture_output=True, encoding="utf-8", errors="replace",
                env=dict(os.environ, F5_TTS_DATA_DIR=temp, TTS_API_TOKEN="", F5_STUDIO_TEST_CHILD="1"),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if os.getenv("F5_STUDIO_TEST_CHILD") == "1":
    from fastapi.testclient import TestClient

    from services import tts_server as server

    class ServiceTests(unittest.TestCase):
        def setUp(self):
            directory = self.enterContext(tempfile.TemporaryDirectory())
            self.audio = Path(directory) / "voice.wav"
            self.audio.write_bytes(b"fake")
            self.path = Path(directory) / "voices.json"
            self.path.write_text(json.dumps({"voices": {
                "u_1_s1": {"managed": True, "owner_user_id": "1", "prompt_audio": "voice.wav", "public": True},
                "private": {"public": False, "allowed_users": ["1"], "prompt_audio": "voice.wav"},
                "malformed": {"public": "false", "prompt_audio": "voice.wav"},
            }}), encoding="utf-8")
            self.cat = server.VoiceCatalog(data_dir=Path(directory))
            self.enterContext(patch.object(server, "catalog", self.cat))
            self.enterContext(patch.object(server, "_priority", server._InferencePriority()))
            self.infer = self.enterContext(patch.object(server.manager, "infer_wav_bytes", return_value=b"fake"))
            self.client = TestClient(server.app)
            self.addCleanup(self.client.close)
            self.revision = self.client.get("/voices").json()["voices"][0]["revision"]
            self.arguments = dict(voice_id="u_1_s1", tts_text="測試", studio=True, studio_revision=self.revision)

        def request(self, **params):
            return self.client.post("/tts_by_voice", data={**self.arguments, **params})

        def test_options_and_auth(self):
            self.assertTrue(self.client.get("/").json()["studio_supported"])
            self.assertFalse(self.client.get("/").json()["studio_busy"])
            with patch.dict(os.environ, {"TTS_API_TOKEN": "test-only"}):
                self.assertEqual(self.request().status_code, 401)
            for params in (dict(studio=False, seed=5), dict(seed=-1), dict(seed=2**31), dict(nfe_step=7),
                           dict(nfe_step=65), dict(speed=1.51), dict(speed=0.69), dict(tts_text="x" * 201)):
                self.assertEqual(self.request(**params).status_code, 400)
            self.assertEqual(self.request(voice_id="private", user_id="1").status_code, 403)
            self.assertEqual(self.request(voice_id="malformed").status_code, 403)
            self.assertEqual(self.request(studio_revision="").status_code, 409)
            with server.manager._lock:
                self.assertTrue(self.client.get("/").json()["studio_busy"])
                self.assertEqual(self.request().status_code, 503)
            self.infer.assert_not_called()
            self.assertEqual(self.request(seed=0, speed=0.7, nfe_step=8).status_code, 200)
            self.assertEqual(self.infer.call_args.kwargs["seed"], 0)
            self.assertFalse(self.infer.call_args.kwargs["ref_path"].exists())
            self.assertTrue(self.audio.exists())

        def test_catalog_and_visibility(self):
            self.audio.write_bytes(b"replaced")
            self.assertEqual(self.request().status_code, 409)
            route = "/voices/u_1_s1/visibility"
            data = dict(public=False, expected_revision=self.revision)
            self.assertEqual(self.client.post(route, data=data).status_code, 409)
            self.assertTrue(self.cat.get_voice("u_1_s1")["public"])
            data["expected_revision"] = self.cat.list_voices()[0]["revision"]
            self.assertEqual(self.client.post(route, data=data).status_code, 200)
            self.assertEqual(self.request(user_id="1").status_code, 403)
            self.infer.assert_not_called()

        def test_broken_reload_cannot_reuse_public_snapshot(self):
            self.path.write_text("{", encoding="utf-8")
            os.utime(self.path, (10, 10))
            self.assertEqual(self.request().status_code, 409)
            self.infer.assert_not_called()

        def test_revocation_during_generation_discards_output(self):
            def revoke(**kwargs):
                self.cat.set_user_clone_visibility("u_1_s1", False)
                return b"fake"

            self.infer.side_effect = revoke
            self.assertEqual(self.request().status_code, 403)
            self.assertFalse(self.client.get("/").json()["studio_busy"])

        def test_foreground_cooldown(self):
            self.assertEqual(asyncio.run(server.tts_by_voice("測試", "u_1_s1")).body, b"fake")
            self.assertTrue(self.client.get("/").json()["studio_busy"])
            self.assertEqual(self.request().status_code, 503)
            self.infer.assert_called_once()

        def test_cancelled_requests_still_hold_capacity(self):
            async def check(studio):
                started = threading.Event()
                release = threading.Event()

                def blocked(**kwargs):
                    started.set()
                    release.wait(5)
                    return b"fake"

                self.infer.side_effect = blocked
                task = asyncio.create_task(server.tts_by_voice(**{**self.arguments, "studio": studio}))
                try:
                    self.assertTrue(await asyncio.to_thread(started.wait, 2))
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    with self.assertRaises(server.HTTPException) as error:
                        await server.tts_by_voice(**self.arguments)
                    self.assertEqual(error.exception.status_code, 503)
                finally:
                    release.set()

            asyncio.run(check(True))
            self.assertFalse(server._priority.busy())
            asyncio.run(check(False))
            self.assertTrue(server._priority.busy())
