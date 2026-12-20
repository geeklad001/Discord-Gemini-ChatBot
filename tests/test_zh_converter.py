"""Unit tests for Taiwan Traditional Chinese normalization and prompt/pipeline wiring."""

from __future__ import annotations

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from google.genai import types

from core import chat_pipeline, zh_converter
from core.config import RUNTIME_CONFIG_ALLOWED_KEYS, BotSettings
from engines import assistant_db


def _make_settings(**overrides) -> BotSettings:
    base = dict(
        env_file=".env.community",
        bot_instance_name="ZhConverterTestBot",
        discord_bot_token="test-token",
        gemini_api_key="test-key",
        target_channel_id=1001,
        enable_japanese_mode=False,
        enable_flashcard_mode=False,
        enable_game_wiki=False,
        enable_board_games=False,
        enable_voice_tts=False,
        enable_safety_guardrail=True,
        enforce_traditional_chinese=True,
        general_prompt_file="general_prompt_community.txt",
        system_prompt_file="system_prompt.txt",
    )
    base.update(overrides)
    return BotSettings(**base)


class TestZhConverter(unittest.TestCase):
    def test_mixed_simplified_and_disambiguation(self):
        cases = {
            "这关其實不难，重点是确认隊友位置。": "這關其實不難，重點是確認隊友位置。",
            "发现他的头发变长了": "發現他的頭髮變長了",
            "以后皇后也会出场": "以後皇后也會出場",
            "你在哪里？距离大概三公里": "你在哪裡？距離大概三公里",
            "你在干嘛，把桌面擦干净，别干扰我吃饼干": "你在幹嘛，把桌面擦乾淨，別干擾我吃餅乾",
            "这方面的面条很好吃": "這方面的麵條很好吃",
            "我只有一只猫": "我只有一隻貓",
            "已经准备好并批准了": "已經準備好並批准了",
            "僵尸学园9周年回复与恢复": "殭屍學園9週年回覆與恢復",
            "僵屍學園測試": "殭屍學園測試",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(zh_converter.to_traditional_tw(raw), expected)

    def test_taiwan_usage_preservation(self):
        preserved = [
            "台灣",
            "台服",
            "台北",
            "平台",
            "後台",
            "工作台",
            "台詞",
            "水系",
            "火系",
            "傷害數據",
            "支持你",
            "臺灣",
        ]
        for text in preserved:
            with self.subTest(text=text):
                self.assertEqual(zh_converter.to_traditional_tw(text), text)

        self.assertEqual(zh_converter.to_traditional_tw("台湾玩家"), "台灣玩家")
        self.assertEqual(zh_converter.to_traditional_tw("台风来了"), "颱風來了")
        self.assertEqual(zh_converter.to_traditional_tw("买了一盏台灯"), "買了一盞檯燈")
        self.assertEqual(zh_converter.to_traditional_tw("台服后台更新了台词"), "台服後台更新了台詞")

    def test_protected_spans_preserved_verbatim(self):
        raw = (
            "说明在这里：\n"
            "```python\n"
            "msg = '这是简体代码不要转换'\n"
            "```\n"
            "请参考 `简单变量` 和 https://example.com/简单路径?q=测试 "
            "以及 <@123456789012345678> <#987654321098765432> <:emoji:111222333444555666> "
            "还有韩文 좀비고등학교 攻略。"
        )
        out = zh_converter.to_traditional_tw(raw)
        self.assertIn("說明在這裡：", out)
        self.assertIn("請參考", out)
        self.assertIn("msg = '这是简体代码不要转换'", out)
        self.assertIn("`简单变量`", out)
        self.assertIn("https://example.com/简单路径?q=测试", out)
        self.assertIn("<@123456789012345678>", out)
        self.assertIn("<#987654321098765432>", out)
        self.assertIn("<:emoji:111222333444555666>", out)
        self.assertIn("좀비고등학교", out)
        self.assertIn("還有韓文", out)

    def test_japanese_dual_mode_and_kana_protection(self):
        dual_raw = (
            "[JP]\n"
            "明日は図書館に行く予定だよ。簡単で楽しいね。\n"
            "[ZH]\n"
            "中文翻译：明天打算去图书馆，简单又开心。\n"
            "重点单字：図書館（としょかん）、簡単（かんたん）、美味（おい）しい。"
        )
        dual_out = zh_converter.to_traditional_tw(dual_raw, is_japanese_dual_mode=True)
        self.assertIn("[JP]\n明日は図書館に行く予定だよ。簡単で楽しいね。\n[ZH]", dual_out)
        self.assertIn("中文翻譯：明天打算去圖書館，簡單又開心。", dual_out)
        self.assertIn("重點單字：図書館（としょかん）、簡単（かんたん）、美味（おい）しい。", dual_out)

        # Standalone Kana sentence + Chinese gloss in parens
        mixed = "明日は図書館に行きます。（明天要去图书馆。）\n日本人常说「図書館で勉強する」。"
        mixed_out = zh_converter.to_traditional_tw(mixed)
        self.assertIn("明日は図書館に行きます。", mixed_out)
        self.assertIn("明天要去圖書館。", mixed_out)
        self.assertIn("日本人常說「図書館で勉強する」。", mixed_out)

        # JP-only output without [ZH] stays untouched in dual mode
        jp_only = "[JP]\n今日は簡単だったね。"
        self.assertEqual(zh_converter.to_traditional_tw(jp_only, is_japanese_dual_mode=True), jp_only)

    def test_user_requested_simplified_chinese_detection(self):
        self.assertTrue(zh_converter.user_requested_simplified_chinese("請幫我翻成簡體中文"))
        self.assertTrue(zh_converter.user_requested_simplified_chinese("请用简体回复我"))
        self.assertTrue(zh_converter.user_requested_simplified_chinese("可以輸出簡中版本嗎"))
        self.assertTrue(zh_converter.user_requested_simplified_chinese("簡體中文翻譯這段"))
        self.assertFalse(zh_converter.user_requested_simplified_chinese("為什麼你會輸出簡體字？"))
        self.assertFalse(zh_converter.user_requested_simplified_chinese("不要用簡體中文回覆"))
        self.assertFalse(zh_converter.user_requested_simplified_chinese("怎麼一直輸出簡體"))
        self.assertFalse(zh_converter.user_requested_simplified_chinese("EP2H 有什麼攻略"))

    def test_fallback_map_when_opencc_unavailable(self):
        with patch.object(zh_converter, "_get_opencc", return_value=None):
            self.assertEqual(
                zh_converter.to_traditional_tw("这个简单说明请确认台服数据"),
                "這個簡單說明請確認台服數據",
            )


class TestZhEnforcementIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test_zh.db")
        self.prev_env = os.environ.get("DB_NAME")
        os.environ["DB_NAME"] = self.db_path
        assistant_db.init_db()

    def tearDown(self):
        if self.prev_env is None:
            os.environ.pop("DB_NAME", None)
        else:
            os.environ["DB_NAME"] = self.prev_env
        self.tmp.cleanup()

    def test_runtime_config_allows_enforce_traditional_chinese(self):
        self.assertIn("enforce_traditional_chinese", RUNTIME_CONFIG_ALLOWED_KEYS)

    def test_build_dynamic_system_instruction_includes_rule_before_personal_memory(self):
        settings = _make_settings(enable_japanese_mode=False, enforce_traditional_chinese=True)
        assistant_db.add_memory("稱呼我測試君", user_name="測試君", user_id=42, scope="personal")
        msg = SimpleNamespace(
            id=1,
            channel=SimpleNamespace(id=1001, parent_id=None),
            author=SimpleNamespace(id=42, display_name="測試君"),
            clean_content="你好",
        )
        prompt_general = chat_pipeline.build_dynamic_system_instruction(
            settings=settings,
            prompt_filename="general_prompt_community.txt",
            default_fallback="fallback",
            message=msg,
        )
        idx_zh_rule = prompt_general.index("【繁體中文輸出規範】")
        idx_personal = prompt_general.index(assistant_db.PERSONAL_MEMORY_BLOCK_MARKER)
        self.assertLess(idx_zh_rule, idx_personal)

        settings_jp = _make_settings(enable_japanese_mode=True, enforce_traditional_chinese=True)
        prompt_jp = chat_pipeline.build_dynamic_system_instruction(
            settings=settings_jp,
            prompt_filename="system_prompt.txt",
            default_fallback="fallback",
            message=msg,
        )
        self.assertIn("`[ZH]` 區塊的中文一律嚴格使用台灣正體（繁體）中文", prompt_jp)

        settings_off = _make_settings(enforce_traditional_chinese=False)
        prompt_off = chat_pipeline.build_dynamic_system_instruction(
            settings=settings_off,
            prompt_filename="general_prompt_community.txt",
            default_fallback="fallback",
            message=msg,
        )
        self.assertNotIn("【繁體中文輸出規範】", prompt_off)

    async def test_prepare_and_generate_chat_response_normalizes_and_respects_flags(self):
        raw_reply = "这个台服攻略简单确认过，请先看说明。"
        fake_resp = SimpleNamespace(text=raw_reply, usage_metadata=None)

        async def _run(settings: BotSettings, user_text: str) -> str:
            msg = SimpleNamespace(
                id=10,
                channel=SimpleNamespace(id=1001, parent_id=None),
                author=SimpleNamespace(id=7, display_name="阿明"),
                clean_content=user_text,
                attachments=[],
            )
            contents = [types.Content(role="user", parts=[types.Part.from_text(text=f"[阿明]: {user_text}")])]
            with patch(
                "core.chat_pipeline.generate_with_fallback",
                new=AsyncMock(return_value=(fake_resp, "qwen4-35b")),
            ):
                reply, _used = await chat_pipeline.prepare_and_generate_chat_response(
                    gemini_client=object(),
                    settings=settings,
                    message=msg,
                    contents=contents,
                    system_prompt_fn=chat_pipeline.get_current_general_prompt,
                    base_temperature=0.7,
                    context_label="日常群聊",
                )
            return reply

        out_on = await _run(_make_settings(enforce_traditional_chinese=True), "有什麼攻略")
        self.assertEqual(out_on, "這個台服攻略簡單確認過，請先看說明。")

        out_off = await _run(_make_settings(enforce_traditional_chinese=False), "有什麼攻略")
        self.assertEqual(out_off, raw_reply)

        out_user_req = await _run(
            _make_settings(enforce_traditional_chinese=True),
            "請幫我翻成簡體中文輸出",
        )
        self.assertEqual(out_user_req, raw_reply)


if __name__ == "__main__":
    unittest.main()
