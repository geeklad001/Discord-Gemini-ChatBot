import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import stage_tts_voices as staging


class PresetTests(unittest.TestCase):
    def test_stage_and_merge(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            lab = root / "lab"
            (lab / "selected8").mkdir(parents=True)
            audio = b"approved"
            digest = hashlib.sha256(audio).hexdigest()
            (root / "original.wav").write_bytes(audio)
            (lab / "new.wav").write_bytes(audio)
            selection = json.dumps(
                {
                    "voices": [
                        {"id": "01", "existing_public_voice": "original"},
                        {
                            "id": "V2",
                            "reference": "new.wav",
                            "sha256": digest,
                            "speed": 0.82,
                            "name": "麥塊村民",
                            "prompt": "test",
                            "seed": 719,
                            "steps": 32,
                        },
                    ]
                }
            ).encode()
            (lab / "selected8/selection.json").write_bytes(selection)
            catalog = {
                "orig": {"name": "original", "public": True, "prompt_audio": "original.wav"},
                "private": {"name": "private", "public": False, "prompt_audio": "missing.wav"},
            }
            src = root / "voices.json"
            src.write_text(json.dumps({"voices": catalog}), encoding="utf-8")
            with patch.multiple(staging, SELECTION_HASH=hashlib.sha256(selection).hexdigest(), ORIGINAL_HASH=digest):
                staging.stage(lab, root, lab / "stage")
                self.assertEqual(set(json.loads((lab / "stage/voices.json").read_bytes())["voices"]), {"orig", "V2"})
                staging.stage(lab, root, lab / "merge", merge_plan=True)
                merged = json.loads((lab / "merge/voices.json").read_bytes())["voices"]
                self.assertEqual(merged.pop("V2")["nfe_step"], 32)
                self.assertEqual(merged, catalog)
                self.assertEqual(len(list((lab / "merge").rglob("*.wav"))), 1)
                (lab / "new.wav").write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    staging.stage(lab, root, lab / "bad")
                self.assertFalse((lab / "bad").exists())
                catalog["orig"]["public"] = False
                src.write_text(json.dumps({"voices": catalog}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "public voice"):
                    staging.stage(lab, root, lab / "bad")

    def test_f5_api(self):
        root = Path(__file__).resolve().parents[1]
        python = root / ".venv_tts" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not python.is_file():
            self.skipTest("F5 service environment unavailable")
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run(
                [str(python), "-m", "unittest", "tests.test_f5_preset_catalog.ServiceTests"],
                cwd=root,
                timeout=90,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env=dict(os.environ, F5_TTS_DATA_DIR=temp, TTS_API_TOKEN="", F5_TEST_CHILD="1"),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if os.getenv("F5_TEST_CHILD") == "1":
    from fastapi.testclient import TestClient

    from services import tts_server as server

    class ServiceTests(unittest.TestCase):
        def test_service(self):
            temp = tempfile.TemporaryDirectory()
            self.addCleanup(temp.cleanup)
            folder = Path(temp.name)
            audio = folder / "test.wav"
            audio.write_bytes(b"ref")
            (folder / "voices.json").write_text(
                json.dumps(
                    {
                        "voices": {
                            "V2": {"prompt_audio": "test.wav", "speed": 0.82, "nfe_step": 32, "public": True},
                            "u_1_s1": {"prompt_audio": "test.wav", "managed": True, "owner_user_id": "1"},
                        }
                    }
                ),
                encoding="utf-8",
            )
            cat = server.VoiceCatalog(data_dir=folder)
            self.enterContext(patch.object(server, "catalog", cat))
            revision = cat.list_voices()[0]["revision"]
            self.assertTrue(revision)
            audio.write_bytes(b"new reference")
            self.assertNotEqual(cat.list_voices()[0]["revision"], revision)
            cat.set_user_clone_visibility("u_1_s1", True)
            cat.reload()
            self.assertEqual(cat.get_voice("V2")["nfe_step"], 32)
            client = TestClient(server.app)

            def request(voice_id="V2", **params):
                return client.post("/tts_by_voice", data=dict(voice_id=voice_id, tts_text="test", **params))

            with patch.object(server.manager, "infer_wav_bytes", return_value=b"wav") as infer:
                self.assertEqual(request(speed_multiplier=1.2).status_code, 200)
                self.assertAlmostEqual(infer.call_args.kwargs["speed"], 0.984)
                self.assertEqual(infer.call_args.kwargs["nfe_step"], 32)
                self.assertEqual(request(speed_multiplier=0.7).status_code, 200)
                self.assertEqual(infer.call_args.kwargs["speed"], 0.7)
                self.assertEqual(request(speed=1.1, nfe_step=20).status_code, 200)
                self.assertEqual(infer.call_args.kwargs["speed"], 1.1)
                self.assertEqual(infer.call_args.kwargs["nfe_step"], 20)
                self.assertEqual(request("u_1_s1").status_code, 200)
                self.assertIsNone(infer.call_args.kwargs["nfe_step"])
                self.assertEqual(request(speed=1, speed_multiplier=1).status_code, 400)
                self.assertEqual(request(speed_multiplier=2).status_code, 400)
                cat.set_user_clone_visibility("u_1_s1", False)
                self.assertEqual(request("u_1_s1").status_code, 403)
                self.assertEqual(infer.call_count, 4)
