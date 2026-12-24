"""Community feedback 12: both observed positions of unsolicited stage directions."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from core.chat.prompts import _direct_chat_reply, prepare_and_generate_chat_response
from core.config import BotSettings

NARRATED = "看著你的截圖，忍不住輕笑了一聲，伸手揉了揉你的頭髮。\n\n「資料中只有這段。」\n\n收回手，靠回椅子上，語氣認真：\n\n「未來是否登場仍未知。」"


class DirectChat(unittest.IsolatedAsyncioTestCase):
    def test_aside_between_quotes_and_verbatim_cases(self):
        reply = "「有些角色只登場一次。」\n\n看你一臉意外的樣子，順手把飲料推開，語氣帶點調侃：\n\n「要查哪一位？」"
        self.assertEqual(_direct_chat_reply(reply), "有些角色只登場一次。\n\n要查哪一位？")
        for text in ("「原文」", "「台詞」\n\n這句出自第一章。", "原文如下\n\n" + reply):
            self.assertEqual(_direct_chat_reply(text), text)

    async def test_plain_vs_creative_and_rpg(self):
        settings = BotSettings("test", "bot", "tok", "key", 42)
        policy = dict(enable_wiki=False, enable_board_games=False, enable_tools=False)
        for question, rpg, direct in (("還真的都沒怎麼出現", False, True), ("幫我寫一段劇本", False, False),
                                      ("接下來呢", True, False), ("翻譯原文", False, False)):
            msg = NS(channel=NS(id=42), clean_content=question, author=NS(display_name="test"))
            generate = AsyncMock(return_value=(NS(text=NARRATED, usage_metadata=None), "test"))
            with (
                patch("core.chat.prompts.resolve_channel_policy", return_value=policy),
                patch("core.chat_pipeline.is_rpg_context", return_value=rpg),
                patch("core.chat_pipeline.generate_with_fallback", generate),
            ):
                reply, _ = await prepare_and_generate_chat_response(
                    None, settings, msg, [], lambda *_args, **_kw: "test", 0.5, "日常群聊"
                )
            self.assertEqual("一般群聊請直接回覆" in generate.await_args.kwargs["config"].system_instruction, direct)
            self.assertEqual("伸手" in reply, not direct)
