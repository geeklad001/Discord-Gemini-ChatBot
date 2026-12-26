"""Regression tests for the optional per-request F5 Taiwan readings."""

import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from core.config import load_settings
from engines.tts.cache import AudioLRUCache
from engines.tts.synthesizer import HybridTtsSynthesizer
from services.f5_pronunciation import PronunciationModel, apply_readings

ROOT = Path(__file__).resolve().parents[1]


class TestTaiwanReadings(unittest.TestCase):
    def test_additional_readings_only_change_the_target_syllable(self):
        for word, old, target in (
            ("星期", "xing1 qi1", "xing1 qi2"),
            ("日期", "ri4 qi1", "ri4 qi2"),
            ("期待", "qi1 dai4", "qi2 dai4"),
            ("期間", "qi1 jian1", "qi2 jian1"),
            ("假期", "jia4 qi1", "jia4 qi2"),
            ("企業", "qi3 ye4", "qi4 ye4"),
            ("企劃", "qi3 hua4", "qi4 hua4"),
            ("危險", "wei1 xian3", "wei2 xian3"),
            ("危機", "wei1 ji1", "wei2 ji1"),
            ("微波", "wei1 bo1", "wei2 bo1"),
            ("暫時", "zan4 shi2", "zhan4 shi2"),
            ("打擊", "da3 ji1", "da3 ji2"),
            ("配樂", "pei4 le4", "pei4 yue4"),
        ):
            with self.subTest(word=word):
                self.assertEqual(apply_readings(word, word, old.split() * 2), old.split() + target.split())
        self.assertEqual(apply_readings("", "假期間", ["jia3", "qi1", "jian1"]), ["jia3", "qi2", "jian1"])
        for phrase in ("快樂團隊", "體重複查", "說服務好", "危，險"):
            tokens = list(phrase)
            self.assertEqual(apply_readings("", phrase, tokens), tokens)
        # MOE《國語辭典簡編本》maps 微小 -> wei2 xiao3; disabling MOE leaves it untouched.
        self.assertEqual(apply_readings("", "微小", ["wei1", "xiao3"]), ["wei2", "xiao3"])
        self.assertEqual(
            apply_readings("", "微小", ["wei1", "xiao3"], use_moe_lexicon=False),
            ["wei1", "xiao3"],
        )

    def test_music_reading_is_word_scoped(self):
        prompt = "音樂。"
        sentence = "聽音樂讓我很快樂，音樂會。"
        tokens = "yin1 le4 。 ting1 yin1 le4 rang4 wo3 hen3 kuai4 le4 ， yin1 le4 hui4 。".split()
        expected = "yin1 le4 。 ting1 yin1 yue4 rang4 wo3 hen3 kuai4 le4 ， yin1 yue4 hui4 。".split()
        self.assertEqual(apply_readings(prompt, sentence, tokens), expected)
        self.assertEqual(apply_readings("", "因樂", ["yin1", "le4"]), ["yin1", "le4"])
        self.assertEqual(apply_readings("", "音，樂", ["yin1", "，", "le4"]), ["yin1", "，", "le4"])

    def test_alignment_preserves_prompt_homophones_spaces_and_mixed_text(self):
        prompt, sentence = "垃圾。", "拉機 A2 垃圾車，倒垃圾！"
        tokens = [
            " ",
            "la1",
            " ",
            "ji1",
            "。",
            " ",
            "la1",
            " ",
            "ji1",
            " ",
            "A",
            "2",
            " ",
            "la1",
            " ",
            "ji1",
            " ",
            "che1",
            "，",
            " ",
            "dao4",
            " ",
            "la1",
            " ",
            "ji1",
            "！",
        ]
        out = apply_readings(prompt, sentence, tokens)
        self.assertEqual("".join(out), " la1 ji1。 la1 ji1 A2 le4 se4 che1， dao4 le4 se4！")
        self.assertEqual(tokens.count("la1"), 4)
        self.assertEqual(apply_readings(prompt, sentence, tokens[:-1]), tokens[:-1])
        self.assertEqual(apply_readings("", "垃，圾", ["la1", "，", "ji1"]), ["la1", "，", "ji1"])

    def test_chunk_order_is_independent_and_ambiguous_keys_stay_unchanged(self):
        model = Mock()
        model.sample.side_effect = lambda text, **kw: text[0]
        chunks = ["蝸牛", "角色", "垃圾", "拉機"]
        table = {"蝸牛": ["wo1", "niu2"], "角色": ["jue2", "se4"], "垃圾": ["la1", "ji1"], "拉機": ["la1", "ji1"]}

        def tokenize(rows):
            return [table[row] for row in rows]

        adapter = PronunciationModel(model, "", chunks, tokenize)
        with ThreadPoolExecutor(4) as pool:
            out = list(pool.map(lambda s: adapter.sample(text=tokenize([s]), duration=90), reversed(chunks)))
        self.assertEqual(out, [["la1", "ji1"], ["la1", "ji1"], ["jiao3", "se4"], ["gua1", "niu2"]])
        self.assertEqual(model.sample.call_args.kwargs["duration"], 90)
        other = PronunciationModel(model, "", ["垃圾"], tokenize)
        self.assertEqual(other.sample(text=tokenize(["垃圾"])), ["le4", "se4"])
        self.assertEqual(adapter.sample(text=tokenize(["拉機"])), ["la1", "ji1"])

    def test_independent_settings(self):
        base = {"DISCORD_BOT_TOKEN": "test", "GEMINI_API_KEY": "test", "TARGET_CHANNEL_ID": "123"}
        for jp in ("true", "false"):
            env = dict(base, ENABLE_JAPANESE_MODE=jp)
            self.assertTrue(load_settings(environ=dict(env, TTS_F5_TAIWAN_READINGS="true")).tts_f5_taiwan_readings)
            self.assertTrue(load_settings(environ=env).tts_f5_taiwan_readings)
            self.assertFalse(load_settings(environ=dict(env, TTS_F5_TAIWAN_READINGS="false")).tts_f5_taiwan_readings)

    def test_service_form_and_private_voice_access(self):
        python = ROOT / ".venv_tts" / "Scripts" / "python.exe"
        if not python.is_file():
            self.skipTest("Optional F5 environment unavailable")
        script = """
from unittest.mock import patch
from pathlib import Path
from fastapi.testclient import TestClient
from services import tts_server as srv
private = dict(id="clone", prompt_audio_path=Path(srv.__file__), prompt_text="垃圾。", speed=1,
               public=False, allowed_users=["72"])
client = TestClient(srv.app)
data = dict(voice_id="clone", tts_text="垃圾車")
with patch.object(srv.catalog, "get_voice", return_value=private), \\
     patch.object(srv.manager, "infer_wav_bytes", return_value=b"audio") as infer, \\
     patch.dict("os.environ", {"TTS_API_TOKEN": ""}):
    for flag in [True, False]:
        fields = dict(data, taiwan_readings="true") if flag else data
        assert client.post("/tts_by_voice", data=fields).status_code == 403
        infer.assert_not_called()
        res = client.post("/tts_by_voice", data=dict(fields, user_id="72"))
        assert res.status_code == 200, res.text
        assert infer.call_args.kwargs["taiwan_readings"] is flag
        assert infer.call_args.kwargs["ref_text"] == "垃圾。"
        assert infer.call_args.kwargs["gen_text"] == "垃圾車"
        infer.reset_mock()
"""
        proc = subprocess.run(
            [str(python), "-X", "utf8", "-c", script],
            cwd=ROOT,
            capture_output=True,
            encoding="utf8",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


class TestReadingRouting(unittest.IsolatedAsyncioTestCase):
    async def test_profile_cache_form_and_japanese_bypass(self):
        cache = AudioLRUCache()
        for enabled in (False, True):
            synth = HybridTtsSynthesizer("http://localhost", cache=cache, f5_taiwan_readings=enabled)
            clip = b"taiwan" if enabled else b"default"
            with (
                patch.object(synth.f5_client, "voice_revision", new=AsyncMock(return_value="v1")),
                patch.object(synth.f5_client, "_f5_request", new=AsyncMock(return_value=(200, clip))) as request,
                patch.object(synth, "synthesize_edge", new=AsyncMock(return_value=(b"jp", "mp3"))),
            ):
                for _ in range(2):
                    result = await synth.synthesize("角色", "f5:clone", user_id=72)
                    self.assertEqual(result, (clip, "wav", False))
                result = await synth.synthesize("角色", "f5:clone", user_id=72, force_japanese=True)
                self.assertEqual(result[0], b"jp")
                request.assert_awaited_once()
                form = request.call_args.kwargs["data"]
                values = {meta["name"]: val for meta, _, val in form._fields}
                self.assertEqual(values.get("taiwan_readings"), "true" if enabled else None)
                self.assertEqual(values["tts_text"], "角色。")
                self.assertEqual(values["user_id"], "72")
                await synth.synthesize("角色", "f5:clone", user_id=73)
                self.assertEqual(request.await_count, 2)
            await synth.close()
