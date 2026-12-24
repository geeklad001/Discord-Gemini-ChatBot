import unittest

from scripts.screen_f5_readings import screen, syllables
from services.f5_pronunciation import BASE_READINGS, REGIONAL_READINGS, apply_readings


class TestReadingScreen(unittest.TestCase):
    def test_exact_positions_and_uncertain_audio(self):
        row = dict(text="音樂，快樂！", targets=["ㄩㄝ4"], positions=[1], before="a.wav", after="b.wav", changed=True)
        a = "jㄧㄣ1ㄌㄜ4ㄎㄨㄞ4jㄩㄝ4"
        b = "jㄧㄣ1jㄩㄝ4ㄎㄨㄞ4ㄌㄜ5"
        self.assertEqual(syllables("ㄓㄭ+2ㄘㄭ-4"), ["ㄓ2", "ㄘ4"])
        valid = screen(row, {"a": a, "b": b})
        self.assertFalse(valid["priority"])
        self.assertEqual(valid["scores"], {"before": 0, "after": 1})
        self.assertTrue(screen(row, {"a": a, "b": a})["priority"])
        self.assertIsNone(screen(row, {"a": a, "b": b + "ㄚ1"})["scores"]["after"])
        self.assertTrue(screen(row, {})["priority"])

    def test_regional_and_approved_words(self):
        self.assertEqual(len(BASE_READINGS), 17)
        for word, expected in {
            "品質": "pin3 zhi2",
            "材質": "cai2 zhi2",
            "性質": "xing4 zhi2",
            "質量": "zhi2 liang4",
            "研究": "yan2 jiu4",
            "熟悉": "shou2 xi1",
            "熟練": "shou2 lian4",
            "暫停": "zhan4 ting2",
            "延期": "yan2 qi2",
            "突然": "tu2 ran2",
            "突破": "tu2 po4",
            "微笑": "wei2 xiao4",
            "攻擊": "gong1 ji2",
            "反擊": "fan3 ji2",
        }.items():
            with self.subTest(word=word):
                tokens = expected.split()
                self.assertEqual(len(REGIONAL_READINGS[word]), 1)
                tokens[next(iter(REGIONAL_READINGS[word]))] = "original"
                self.assertEqual(apply_readings("", word, tokens), expected.split())
