"""Regression tests for the scoped Taiwan Mandarin polyphone rules."""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock

from services.f5_pronunciation import (
    POLYPHONE_READINGS,
    PronunciationModel,
    apply_readings,
    get_moe_lexicon_stats,
    has_pronunciation_overrides,
)

ROOT = Path(__file__).resolve().parents[1]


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


class TestZhuQianAndTraditionalPolyphones(unittest.TestCase):
    def test_has_pronunciation_overrides(self):
        self.assertTrue(has_pronunciation_overrides("睡不著"))
        self.assertTrue(has_pronunciation_overrides("乾淨"))
        self.assertTrue(has_pronunciation_overrides("乾著急"))
        self.assertTrue(has_pronunciation_overrides("銀行"))
        self.assertFalse(has_pronunciation_overrides("你好嗎"))
        self.assertFalse(has_pronunciation_overrides(""))

    def test_zhu_all_five_readings_and_productive_patterns(self):
        cases = [
            # zhao2
            ("睡不著", 2, "zhao2"),
            ("睡不著覺", 2, "zhao2"),
            ("睡著了", 1, "zhao2"),
            ("睡得著", 2, "zhao2"),
            ("找不著", 2, "zhao2"),
            ("摸不著頭腦", 2, "zhao2"),
            ("用不著", 2, "zhao2"),
            ("犯不著", 2, "zhao2"),
            ("夠不著", 2, "zhao2"),
            ("看不著", 2, "zhao2"),
            ("買不著", 2, "zhao2"),
            ("找得著", 2, "zhao2"),
            ("摸得著", 2, "zhao2"),
            ("著急", 0, "zhao2"),
            ("著急著", 0, "zhao2"),
            ("著火了", 0, "zhao2"),
            ("著涼了", 0, "zhao2"),
            ("著迷了", 0, "zhao2"),
            ("著魔了", 0, "zhao2"),
            ("乾著急", 1, "zhao2"),
            ("猜著了", 1, "zhao2"),
            # zhe (default neutral aspect marker; F5 vocab uses 'zhe', NOT 'zhe5')
            ("看著你", 1, "zhe"),
            ("笑著說", 1, "zhe"),
            ("等著我", 1, "zhe"),
            ("拿著手機", 1, "zhe"),
            ("寫著作業", 1, "zhe"),
            ("看著名字", 1, "zhe"),
            ("開著錄影", 1, "zhe"),
            ("看著實況", 1, "zhe"),
            ("穿著裝備", 1, "zhe"),
            ("穿著外套", 1, "zhe"),
            ("閉著眼睛", 1, "zhe"),
            ("搭著火車", 1, "zhe"),
            ("吹著涼風", 1, "zhe"),
            ("打著魔王", 1, "zhe"),
            ("走著迷宮", 1, "zhe"),
            ("看著落葉", 1, "zhe"),
            ("背著重傷", 1, "zhe"),
            ("想著想著", 1, "zhe"),
            ("合著眼睛", 1, "zhe"),
            ("編著故事", 1, "zhe"),
            ("大著膽子", 1, "zhe"),
            ("著急著", 2, "zhe"),
            # zhuo2
            ("執著", 1, "zhuo2"),
            ("沉著冷靜", 1, "zhuo2"),
            ("著陸", 0, "zhuo2"),
            ("著眼於", 0, "zhuo2"),
            ("著重在", 0, "zhuo2"),
            ("有著落", 1, "zhuo2"),
            ("為你著想", 2, "zhuo2"),
            ("穿著打扮", 1, "zhuo2"),
            ("著手進行", 0, "zhuo2"),
            ("著實不錯", 0, "zhuo2"),
            ("著裝整齊", 0, "zhuo2"),
            ("附著", 1, "zhuo2"),
            ("黏著", 1, "zhuo2"),
            ("不著邊際", 1, "zhuo2"),
            ("不著痕跡", 1, "zhuo2"),
            # zhao1
            ("高著", 1, "zhao1"),
            ("著數", 0, "zhao1"),
            ("絕著", 1, "zhao1"),
            ("一著不慎", 1, "zhao1"),
            ("棋高一著", 3, "zhao1"),
            # zhu4
            ("著名", 0, "zhu4"),
            ("這本著名小說", 2, "zhu4"),
            ("著作權", 0, "zhu4"),
            ("名著", 1, "zhu4"),
            ("原著", 1, "zhu4"),
            ("顯著", 1, "zhu4"),
            ("土著", 1, "zhu4"),
            ("編著者", 1, "zhu4"),
        ]
        for sentence, zhu_idx, expected in cases:
            with self.subTest(sentence=sentence, idx=zhu_idx):
                tokens = ["x"] * len(sentence)
                out = apply_readings("", sentence, tokens)
                self.assertEqual(out[zhu_idx], expected)

    def test_qian_gan_readings(self):
        for sentence, idx, expected in (
            ("乾淨", 0, "gan1"),
            ("餅乾", 1, "gan1"),
            ("乾杯", 0, "gan1"),
            ("乾脆", 0, "gan1"),
            ("吹乾", 1, "gan1"),
            ("乾掉了", 0, "gan1"),
            ("乾著急", 0, "gan1"),
            ("乾坤", 0, "qian2"),
            ("乾隆", 0, "qian2"),
            ("乾卦", 0, "qian2"),
        ):
            with self.subTest(sentence=sentence, idx=idx):
                tokens = ["x"] * len(sentence)
                out = apply_readings("", sentence, tokens)
                self.assertEqual(out[idx], expected)

    def test_traditional_polyphones_and_boundary_guards(self):
        cases = [
            ("睡覺", "shui4 jue2", "shui4 jiao4"),
            ("睡不著覺", "shui4 bu4 zhu4 jue2", "shui4 bu4 zhao2 jiao4"),
            ("長度", "zhang3 du4", "chang2 du4"),
            ("很長", "hen3 zhang3", "hen3 chang2"),
            ("校長達成", "xiao4 zhang3 da2 cheng2", "xiao4 zhang3 da2 cheng2"),
            ("成為", "cheng2 wei4", "cheng2 wei2"),
            ("作為", "zuo4 wei4", "zuo4 wei2"),
            ("工作為了生活", "gong1 zuo4 wei4 le sheng1 huo2", "gong1 zuo4 wei4 le sheng1 huo2"),
            ("因為人們", "yin1 wei4 ren2 men", "yin1 wei4 ren2 men"),
            ("彈琴", "dan4 qin2", "tan2 qin2"),
            ("子彈", "zi3 dan4", "zi3 dan4"),
            ("調整", "diao4 zheng3", "tiao2 zheng3"),
            ("調高", "diao4 gao1", "tiao2 gao1"),
            ("音調高", "yin1 diao4 gao1", "yin1 diao4 gao1"),
            ("歸還", "gui1 hai2", "gui1 huan2"),
            ("還錢", "hai2 qian2", "huan2 qian2"),
            ("還有", "hai2 you3", "hai2 you3"),
            ("我還願意", "wo3 hai2 yuan4 yi4", "wo3 hai2 yuan4 yi4"),
            ("處理", "chu4 li3", "chu3 li3"),
            ("到處", "dao4 chu4", "dao4 chu4"),
            ("局長處理", "ju2 zhang3 chu4 li3", "ju2 zhang3 chu3 li3"),
            ("回應", "hui2 ying1", "hui2 ying4"),
            ("應該", "ying1 gai1", "ying1 gai1"),
            ("淹沒", "yan1 mei2", "yan1 mo4"),
            ("沒有", "mei2 you3", "mei2 you3"),
            ("累積", "lei4 ji1", "lei3 ji1"),
            ("累了", "lei4 le", "lei4 le"),
            ("興奮", "xing4 fen4", "xing1 fen4"),
            ("高興", "gao1 xing4", "gao1 xing4"),
            ("災難", "zai1 nan2", "zai1 nan4"),
            ("困難", "kun4 nan2", "kun4 nan2"),
            ("寶藏", "bao3 cang2", "bao3 zang4"),
            ("收藏", "shou1 cang2", "shou1 cang2"),
            ("對稱", "dui4 cheng1", "dui4 chen4"),
            ("稱讚", "cheng1 zan4", "cheng1 zan4"),
            ("切斷", "qie4 duan4", "qie1 duan4"),
            ("切換", "qie4 huan4", "qie1 huan4"),
            ("一切開頭", "yi1 qie4 kai1 tou2", "yi1 qie4 kai1 tou2"),
            ("傳記", "chuan2 ji4", "zhuan4 ji4"),
            ("傳說", "chuan2 shuo1", "chuan2 shuo1"),
            ("倒數", "dao4 shu4", "dao4 shu3"),
            ("數不清", "shu4 bu4 qing1", "shu3 bu4 qing1"),
            ("數學", "shu4 xue2", "shu4 xue2"),
            ("教書", "jiao4 shu1", "jiao1 shu1"),
            ("教我", "jiao4 wo3", "jiao1 wo3"),
            ("請教我", "qing3 jiao4 wo3", "qing3 jiao4 wo3"),
            ("請假", "qing3 jia3", "qing3 jia4"),
            ("假裝", "jia3 zhuang1", "jia3 zhuang1"),
            ("測量", "ce4 liang4", "ce4 liang2"),
            ("量體溫", "liang4 ti3 wen1", "liang2 ti3 wen1"),
            ("大量測試", "da4 liang4 ce4 shi4", "da4 liang4 ce4 shi4"),
            ("勉強", "mian3 qiang2", "mian3 qiang3"),
            ("倔強", "jue2 qiang2", "jue2 jiang4"),
            ("堅強", "jian1 qiang2", "jian1 qiang2"),
            ("倒閉", "dao4 bi4", "dao3 bi4"),
            ("壓倒", "ya1 dao4", "ya1 dao3"),
            ("倒垃圾", "dao4 la1 ji1", "dao4 le4 se4"),
            ("空白", "kong4 bai2", "kong1 bai2"),
            ("了結", "le jie2", "liao3 jie2"),
            ("終了", "zhong1 le", "zhong1 liao3"),
            ("走了", "zou3 le", "zou3 le"),
            ("炸雞", "zha4 ji1", "zha2 ji1"),
            ("油炸", "you2 zha4", "you2 zha2"),
            ("炸彈", "zha4 dan4", "zha4 dan4"),
        ]
        for sentence, orig, expected in cases:
            with self.subTest(sentence=sentence):
                self.assertEqual(apply_readings("", sentence, orig.split()), expected.split())

    def test_f5_venv_vocab_and_real_convert_char_to_pinyin(self):
        python = ROOT / ".venv_tts" / "Scripts" / "python.exe"
        if not python.is_file():
            self.skipTest("Optional F5 environment unavailable")
        script = """
from pathlib import Path
from unittest.mock import Mock
import f5_tts.model.utils as f5_utils
from f5_tts.model.utils import convert_char_to_pinyin
from services.f5_pronunciation import READINGS, PronunciationModel

vocab_path = Path(f5_utils.__file__).resolve().parents[1] / "infer" / "examples" / "vocab.txt"
vocab = set(vocab_path.read_text(encoding="utf-8").splitlines())

needed = {"zhao1", "zhao2", "zhuo2", "zhu4", "zhe", "gan1", "qian2"}
for mapping in READINGS.values():
    needed.update(mapping.values())
missing = sorted(tok for tok in needed if tok not in vocab)
assert not missing, f"Tokens missing from F5 vocab.txt: {missing}"

cases = [
    ("睡不著。", "shui4 bu4 zhao2。"),
    ("看著你。", "kan4 zhe ni3。"),
    ("執著。", "zhi2 zhuo2。"),
    ("著名。", "zhu4 ming2。"),
    ("高著。", "gao1 zhao1。"),
    ("乾淨。", "gan1 jing4。"),
    ("乾著急。", "gan1 zhao2 ji2。"),
    ("睡不著覺。", "shui4 bu4 zhao2 jiao4。"),
]
for text, expected in cases:
    model = Mock()
    model.sample.side_effect = lambda text, **kw: text[0]
    adapter = PronunciationModel(model, "", [text], convert_char_to_pinyin)
    out = adapter.sample(text=convert_char_to_pinyin([text]))
    got = "".join(out).strip()
    assert got == expected, f"{text}: expected {expected!r}, got {got!r}"
"""
        proc = subprocess.run(
            [str(python), "-X", "utf8", "-c", script],
            cwd=ROOT,
            capture_output=True,
            encoding="utf8",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


class TestThreeLayerMoeAndG2PW(unittest.TestCase):
    def test_moe_lexicon_loaded_and_regional_overrides(self):
        stats = get_moe_lexicon_stats()
        self.assertGreaterEqual(stats.get("tw_regional", 0), 1500)
        self.assertGreaterEqual(stats.get("trad_diff", 0), 2000)

        for sentence, orig, expected in (
            ("發酵", "fa1 jiao4", "fa1 xiao4"),
            ("牛仔褲", "niu2 zai3 ku4", "niu2 zi3 ku4"),
            ("微風", "wei1 feng1", "wei2 feng1"),
            ("垃圾", "la1 ji1", "le4 se4"),
            ("蝸牛", "wo1 niu2", "gua1 niu2"),
            ("星期", "xing1 qi1", "xing1 qi2"),
            ("研究", "yan2 jiu1", "yan2 jiu4"),
            ("熟悉", "shu2 xi1", "shou2 xi1"),
        ):
            with self.subTest(sentence=sentence):
                self.assertEqual(
                    apply_readings("", sentence, orig.split(), use_moe_lexicon=True),
                    expected.split(),
                )

    def test_layer_precedence_sandhi_and_fallback(self):
        # Layer 1 applies g2pW, preserves 一/不 and 3rd-tone sandhi,
        # Layer 2 overrides regional MOE word, Layer 3 overrides 角色/乾著急.
        sent = "你好，角色乾著急，不發酵。"
        orig = "ni2 hao3 ， jue2 se4 gan1 zhu4 ji2 ， bu2 fa1 jiao4 。".split()
        g2pw = [
            "ni3", "hao3", None,
            "jue2", "se4", "gan1", "zhao1", "ji2", None,
            "bu4", "fa1", "jiao4", None,
        ]
        out = apply_readings("", sent, orig, g2pw_readings=g2pw, use_moe_lexicon=True)
        expected = "ni2 hao3 ， jiao3 se4 gan1 zhao2 ji2 ， bu2 fa1 xiao4 。".split()
        self.assertEqual(out, expected)

        # Skip outdated MOE literary readings (播 bo4 -> keep bo1, 伐 fa1 -> keep fa2)
        sent_oral = "主播在重播節目，伐木。"
        orig_oral = "zhu3 bo1 zai4 zhong4 bo1 jie2 mu4 ， fa2 mu4 。".split()
        g2pw_oral = ["zhu3", "bo4", "zai4", "chong2", "bo4", "jie2", "mu4", None, "fa1", "mu4", None]
        out_oral = apply_readings("", sent_oral, orig_oral, g2pw_readings=g2pw_oral, use_moe_lexicon=True)
        self.assertEqual(
            out_oral,
            "zhu3 bo1 zai4 chong2 bo1 jie2 mu4 ， fa2 mu4 。".split(),
        )

        # Fallback: when g2pw_predict raises, PronunciationModel falls back to Layer 2 + Layer 3.
        model = Mock()
        model.sample.side_effect = lambda text, **kw: text[0]

        def boom(_s: str):
            raise RuntimeError("onnx unavailable")

        def tokenize(rows):
            return ["fa1 jiao4 gan1 zhu4 ji2".split() for _ in rows]

        adapter = PronunciationModel(
            model, "", ["發酵乾著急"], tokenize, g2pw_predict=boom, use_moe_lexicon=True
        )
        got = adapter.sample(text=tokenize(["發酵乾著急"]))
        self.assertEqual(got, "fa1 xiao4 gan1 zhao2 ji2".split())

    def test_real_g2pw_moe_three_layer_pipeline_in_f5_venv(self):
        python = ROOT / ".venv_tts" / "Scripts" / "python.exe"
        g2pw_onnx = ROOT / "data" / "tts_models" / "g2pw" / "g2pw.onnx"
        if not python.is_file() or not g2pw_onnx.is_file():
            self.skipTest("Optional F5/g2pW environment unavailable")
        script = """
from pathlib import Path
from unittest.mock import Mock
import f5_tts.model.utils as f5_utils
from f5_tts.model.utils import convert_char_to_pinyin
from services.f5_g2pw import g2pw_manager
from services.f5_pronunciation import PronunciationModel

vocab_path = Path(f5_utils.__file__).resolve().parents[1] / "infer" / "examples" / "vocab.txt"
vocab = set(vocab_path.read_text(encoding="utf-8").splitlines())

cases = [
    ("把餅乾收乾淨，別乾著急，睡不著覺。", ["gan1", "gan1", "gan1", "zhao2", "zhao2", "jiao4"]),
    ("這個角色在星期五去銀行研究垃圾分類。", ["jiao3", "se4", "qi2", "hang2", "jiu4", "le4", "se4"]),
    ("他發酵失敗，只能吃炸雞跟蛤蜊，順便擲骰子。", ["xiao4", "zha2", "ge2", "li2", "tou2", "zi"]),
]
for text, must_contain in cases:
    model = Mock()
    model.sample.side_effect = lambda text, **kw: text[0]
    adapter = PronunciationModel(
        model,
        "",
        [text],
        convert_char_to_pinyin,
        g2pw_predict=g2pw_manager.predict_sentence_pinyin,
    )
    out = adapter.sample(text=convert_char_to_pinyin([text]))
    tokens = [t for t in out if t.strip() and t not in "，。！？"]
    missing = [t for t in tokens if t not in vocab]
    assert not missing, f"{text}: OOV tokens {missing}"
    for req in must_contain:
        assert req in tokens, f"{text}: expected {req!r} in {tokens}"
"""
        proc = subprocess.run(
            [str(python), "-X", "utf8", "-c", script],
            cwd=ROOT,
            capture_output=True,
            encoding="utf8",
            timeout=90,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
