"""Regression tests for Discord formatting and delivery at the chat boundary."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from core.chat.cards import send_split_messages
from core.chat.discord_format import discord_length, format_discord_text, split_discord_messages
from core.chat.turn_log import TurnLog, current_turn


class DiscordFormatting(unittest.TestCase):
    def test_two_columns_and_horizontal_rule(self):
        raw = "### 說明\n---\n| 卡片 | 原因 |\n|:---|---:|\n| **冰桶** | 詳見圖示 |\n| 其他 | 待確認 |"
        expected = "### 說明\n\n卡片 · 原因\n- **冰桶** — 詳見圖示\n- **其他** — 待確認"
        self.assertEqual(format_discord_text(raw), expected)
        self.assertEqual(format_discord_text(expected), expected)

    def test_multiple_columns_with_inline_code_and_links(self):
        raw = ("名稱 | 原文 | 效果\n---|:---:|---\n"
               r"雪\|冰 | [A|B](https://example.com/a?b=1&d=2) | `HP | MP`" "\n"
               "ねこ | <https://example.com/> | ||ひみつ||\n最後")
        text = format_discord_text(raw)
        self.assertIn(r"- **雪\|冰**", text)
        self.assertIn("  - 原文：[A|B](https://example.com/a?b=1&d=2)", text)
        self.assertIn("  - 效果：`HP | MP`", text)
        self.assertIn("  - 效果：||ひみつ||\n最後", text)

    def test_no_table_and_incomplete_rows_preserved(self):
        for raw in ["A | B\nx | y", "A | B\n--- | ---", "A|B\n---|---\nX|Y|Z",
                    "||保密||\n<:cat:123> | <@123> | `1|2`", "https://example.com/x---y",
                    "A | B\n- 還有 | 記得\n- 下一個 | 測試"]:
            self.assertEqual(format_discord_text(raw), raw)

    def test_fenced_examples_are_opaque(self):
        code = "```markdown\n|卡片|原因|\n|---|---|\n|X|Y|\n---\n```"
        self.assertEqual(format_discord_text(code), code)
        self.assertEqual(list(split_discord_messages(code + "\n---\n後記")), [code + "\n\n後記"])
        self.assertEqual(format_discord_text("```py\nprint(1)"), "```py\nprint(1)\n```")

    def test_fences_each_fit_and_reopen(self):
        text = "```python\n" + ("    print('🤖')\n" * 300) + "```"
        pieces = list(split_discord_messages(text))
        self.assertGreater(len(pieces), 1)
        for p in pieces:
            self.assertTrue(p.startswith("```python\n    print"))
            self.assertTrue(p.endswith("\n```"))
            self.assertLessEqual(discord_length(p), 1900)
        self.assertEqual(sum(p.count("🤖") for p in pieces), 300)

    def test_astral_and_unsplittable_long_lines(self):
        for raw in ["🐈" * 2200, "x" * 1899 + "🐈z", "`" * 4000]:
            pieces = list(split_discord_messages(raw))
            self.assertTrue(all(0 < discord_length(p) <= 1900 for p in pieces))
            self.assertEqual("".join(pieces), raw)
        link = "[原文](https://example.org/" + "t"*220 + ")"
        self.assertEqual(list(split_discord_messages("a"*1880 + link)), ["a"*1880, link])

    def test_expanding_rows_split_after_formatting(self):
        raw = "|a|b|c|\n|---|---|---|\n" + "|x|0|1|\n" * 175
        self.assertLess(len(raw), 1900)
        pieces = list(split_discord_messages(raw))
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(0 < discord_length(p) <= 1900 for p in pieces))
        self.assertEqual(sum(p.count("**x**") for p in pieces), 175)


class DiscordDelivery(unittest.IsolatedAsyncioTestCase):
    async def test_only_first_message_recorded(self):
        turn = TurnLog()
        token = current_turn.set(turn)
        self.addCleanup(current_turn.reset, token)
        sent = [SimpleNamespace(jump_url=url) for url in ("one", "two")]
        channel = SimpleNamespace(send=AsyncMock(side_effect=sent), id=20)
        view = SimpleNamespace()
        count = await send_split_messages(channel, "A|B\n---|---\nx|y\n" + "a"*1900, view=view)
        self.assertEqual(count, 2)
        self.assertIs(view.message, sent[0])
        self.assertEqual(turn.reply_url, "one")
        self.assertIn("- **x** — y", channel.send.await_args_list[0].args[0])
        self.assertNotIn("view", channel.send.await_args_list[1].kwargs)
