"""Unit tests for deterministic kana-to-Romaji conversion and JP view integration."""

import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

from cogs.flashcard_learning_views import build_learning_post
from cogs.flashcard_views import (
    FlashcardStudyView,
    build_daily_lesson_embed,
    build_shadowing_prompt_embed,
)
from engines.jp_romaji import format_reading_with_romaji, kana_to_romaji


class TestJpRomajiConverter(unittest.TestCase):
    def test_basic_hiragana_and_katakana(self):
        self.assertEqual(kana_to_romaji("さくら"), "sakura")
        self.assertEqual(kana_to_romaji("おいしい"), "oishii")
        self.assertEqual(kana_to_romaji("じてんしゃ"), "jitensha")
        self.assertEqual(kana_to_romaji("カタカナ"), "katakana")
        self.assertEqual(kana_to_romaji("テスト"), "tesuto")

    def test_dakuon_handakuon_and_digraphs(self):
        self.assertEqual(kana_to_romaji("がぎぐげご"), "gagigugego")
        self.assertEqual(kana_to_romaji("ぱぴぷぺぽ"), "papipupepo")
        self.assertEqual(kana_to_romaji("きゃく"), "kyaku")
        self.assertEqual(kana_to_romaji("しゃしん"), "shashin")
        self.assertEqual(kana_to_romaji("ちゃわん"), "chawan")
        self.assertEqual(kana_to_romaji("じゃがいも"), "jagaimo")
        self.assertEqual(kana_to_romaji("りょこう"), "ryokou")
        self.assertEqual(kana_to_romaji("びょういん"), "byouin")
        self.assertEqual(kana_to_romaji("ぴょん"), "pyon")

    def test_loanwords_and_prolonged_sound(self):
        self.assertEqual(kana_to_romaji("コーヒー"), "kōhī")
        self.assertEqual(kana_to_romaji("ラーメン"), "rāmen")
        self.assertEqual(kana_to_romaji("ケーキ"), "kēki")
        self.assertEqual(kana_to_romaji("ファイル"), "fairu")
        self.assertEqual(kana_to_romaji("パーティー"), "pātī")
        self.assertEqual(kana_to_romaji("カフェ"), "kafe")
        self.assertEqual(kana_to_romaji("ヴァイオリン"), "vaiorin")
        self.assertEqual(kana_to_romaji("ディスプレー"), "disupurē")
        self.assertEqual(kana_to_romaji("ティッシュ"), "tisshu")

    def test_sokuon(self):
        self.assertEqual(kana_to_romaji("きっぷ"), "kippu")
        self.assertEqual(kana_to_romaji("まっちゃ"), "matcha")
        self.assertEqual(kana_to_romaji("ざっし"), "zasshi")
        self.assertEqual(kana_to_romaji("バッグ"), "baggu")
        self.assertEqual(kana_to_romaji("あっ"), "a")

    def test_syllabic_n(self):
        self.assertEqual(kana_to_romaji("きんえん"), "kin'en")
        self.assertEqual(kana_to_romaji("こんや"), "kon'ya")
        self.assertEqual(kana_to_romaji("にほん"), "nihon")
        self.assertEqual(kana_to_romaji("さんぽ"), "sanpo")

    def test_allowed_punctuation_and_digits(self):
        self.assertEqual(kana_to_romaji("おはよう・ございます"), "ohayou・gozaimasu")
        self.assertEqual(kana_to_romaji("あさ 7じ"), "asa 7ji")
        self.assertEqual(kana_to_romaji("こんにちは！"), "konnichiha！")

    def test_rejects_empty_kanji_and_unsupported_scripts(self):
        self.assertEqual(kana_to_romaji(""), "")
        self.assertEqual(kana_to_romaji("   "), "")
        self.assertEqual(kana_to_romaji("123"), "")
        self.assertEqual(kana_to_romaji("・・・"), "")
        self.assertEqual(kana_to_romaji("漢字"), "")
        self.assertEqual(kana_to_romaji("美味（おい）しい"), "")
        self.assertEqual(kana_to_romaji("hello"), "")
        self.assertEqual(kana_to_romaji("にほんごABC"), "")

    def test_format_reading_with_romaji(self):
        self.assertEqual(format_reading_with_romaji("さくら"), "さくら `sakura`")
        self.assertEqual(format_reading_with_romaji("桜"), "桜")
        self.assertEqual(format_reading_with_romaji(""), "")


class TestJpRomajiViewIntegration(unittest.TestCase):
    def test_build_learning_post_includes_romaji(self):
        lessons = [
            {
                "category": "new",
                "level": "N5",
                "front": "桜",
                "reading": "さくら",
                "meaning": "櫻花",
                "example_jp": "桜が咲いた。",
                "example_zh": "櫻花開了。",
            },
            {
                "category": "grammar",
                "level": "N4",
                "front": "〜てみる",
                "reading": "〜てみる",
                "meaning": "試試看",
            },
        ]
        embed = build_learning_post(date(2026, 12, 25), lessons)
        self.assertIn("**さくら** `sakura`　櫻花", embed.fields[0].value)
        self.assertIn("**〜てみる** `〜temiru`　試試看", embed.fields[1].value)

    def test_build_daily_lesson_embed_kanji_and_kana_only(self):
        kanji_embed = build_daily_lesson_embed({
            "kind": "單字",
            "level": "N5",
            "front": "自転車",
            "reading": "じてんしゃ",
            "meaning": "腳踏車",
        })
        self.assertIn("**讀音**：【じてんしゃ】 `jitensha`", kanji_embed.description)

        kana_embed = build_daily_lesson_embed({
            "kind": "單字",
            "level": "N5",
            "front": "コーヒー",
            "reading": "コーヒー",
            "meaning": "咖啡",
        })
        self.assertIn("**讀音**：【コーヒー】 `kōhī`", kana_embed.description)

    def test_flashcard_study_view_flipped_includes_romaji(self):
        card = {
            "id": 7,
            "deck_id": 1,
            "front": "抹茶",
            "reading": "まっちゃ",
            "pitch": "0",
            "back": "抹茶",
        }
        settings = SimpleNamespace(enable_japanese_mode=True)
        view = FlashcardStudyView(
            bot=MagicMock(),
            gemini_client=MagicMock(),
            settings=settings,
            logger=MagicMock(),
            user_id=1,
            deck_id=1,
            card=card,
            is_flipped=True,
            preloaded_decks=[],
            preloaded_deck_name="預設牌組",
            preloaded_progress={"box": 1, "review_count": 0},
        )
        embed = view.build_embed()
        self.assertIn("**讀音**：【まっちゃ】 `matcha`  *(音調：0)*", embed.description)

    def test_build_shadowing_prompt_embed_includes_romaji(self):
        word_embed = build_shadowing_prompt_embed({
            "target_jp": "切符",
            "reading": "きっぷ",
            "pitch": "0",
            "meaning": "車票",
            "example_jp": "切符を買います。",
        })
        self.assertIn("**假名讀音**：【きっぷ】 `kippu` *(音調：0)*", word_embed.description)

        ex_embed = build_shadowing_prompt_embed({
            "target_jp": "禁煙です。",
            "reading": "きんえん",
            "pitch": "0",
            "meaning": "禁止吸菸。",
            "example_jp": "禁煙です。",
        })
        self.assertIn("**單字讀音**：【きんえん】 `kin'en` *(音調：0)*", ex_embed.description)


if __name__ == "__main__":
    unittest.main()
