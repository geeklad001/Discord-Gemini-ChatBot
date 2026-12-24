"""Regression tests for the scoped Taiwan Mandarin polyphone rules."""

import unittest
from unittest.mock import Mock

from services.f5_pronunciation import POLYPHONE_READINGS, PronunciationModel, apply_readings


class TestTaiwanPolyphones(unittest.TestCase):
    def test_supported_readings(self):
        for word, original, expected in (
            ("銀行", "yin2 xing2", "yin2 hang2"),
            ("行業", "xing2 ye4", "hang2 ye4"),
            ("行員", "xing2 yuan2", "hang2 yuan2"),
            ("行長", "xing2 zhang3", "hang2 zhang3"),
            ("重複", "zhong4 fu4", "chong2 fu4"),
            ("重來", "zhong4 lai2", "chong2 lai2"),
            ("重新", "zhong4 xin1", "chong2 xin1"),
            ("重播", "zhong4 bo1", "chong2 bo1"),
            ("樂團", "le4 tuan2", "yue4 tuan2"),
            ("樂器", "le4 qi4", "yue4 qi4"),
            ("樂曲", "le4 qu1", "yue4 qu3"),
            ("樂隊", "le4 dui4", "yue4 dui4"),
            ("古典樂", "gu3 dian3 le4", "gu3 dian3 yue4"),
            ("管弦樂", "guan3 xian2 le4", "guan3 xian2 yue4"),
            ("聲樂", "sheng1 le4", "sheng1 yue4"),
        ):
            with self.subTest(word=word):
                self.assertIn(word, POLYPHONE_READINGS)
                before = original.split()
                self.assertEqual(apply_readings(word, word, before * 2), before + expected.split())

    def test_overlapping_matches_and_distinct_readings(self):
        for text, original, expected in (
            ("銀行行員", "yin2 xing2 xing2 yuan2", "yin2 hang2 hang2 yuan2"),
            ("銀行行長", "yin2 xing2 xing2 zhang3", "yin2 hang2 hang2 zhang3"),
            ("金銀行業", "jin1 yin2 xing2 ye4", "jin1 yin2 hang2 ye4"),
            ("古典樂曲", "gu3 dian3 le4 qu1", "gu3 dian3 yue4 qu3"),
            ("輕快樂曲", "qing1 kuai4 le4 qu1", "qing1 kuai4 yue4 qu3"),
            ("重量重要重複", "zhong4 liang4 zhong4 yao4 zhong4 fu4",
             "zhong4 liang4 zhong4 yao4 chong2 fu4"),
            ("娛樂樂團", "yu2 le4 le4 tuan2", "yu2 le4 yue4 tuan2"),
        ):
            with self.subTest(text=text):
                self.assertEqual(apply_readings("", text, original.split()), expected.split())

    def test_other_meanings_keep_original_readings(self):
        for text, original in (
            ("快樂團隊", "kuai4 le4 tuan2 dui4"),
            ("娛樂器材", "yu2 le4 qi4 cai2"),
            ("體重複查", "ti3 zhong4 fu4 cha2"),
            ("延長大約", "yan2 chang2 da4 yue1"),
            ("旅行業者", "lv3 xing2 ye4 zhe3"),
            ("遊行長達", "you2 xing2 chang2 da2"),
            ("公司的執行長說", "gong1 si1 de zhi2 xing2 zhang3 shuo1"),
            ("執行長達五年", "zhi2 xing2 chang2 da2 wu3 nian2"),
            ("尊重來賓", "zun1 zhong4 lai2 bin1"),
            ("注重新手", "zhu4 zhong4 xin1 shou3"),
            ("銀，行", "yin2 ， xing2"),
        ):
            with self.subTest(text=text):
                tokens = original.split()
                self.assertEqual(apply_readings("", text, tokens), tokens)

    def test_colliding_chunks_preserve_original_model_input(self):
        model = Mock()
        original = [" ", "yin2", " ", "xing2"]

        def tokenize(rows):
            return [original.copy() for _ in rows]

        for chunks in (["銀行", "銀形"], ["銀形", "銀行"], ["銀行", "銀形", "銀行"]):
            with self.subTest(chunks=chunks):
                adapter = PronunciationModel(model, "", chunks, tokenize)
                adapter.sample(text=[original.copy()])
                model.sample.assert_called_with(text=[original])
