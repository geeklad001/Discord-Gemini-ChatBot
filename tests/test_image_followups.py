"""Feedback 17 regression: referenced screenshots, isolation, OCR and fail-closed replies."""
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from google.genai import types
from PIL import Image

from core.chat.history import _append_referenced_image
from core.chat.prompts import _OCR_CACHE, _extract_current_image_parts, prepare_and_generate_chat_response
from core.chat.turn_log import TurnLog, current_turn, recent_diagnostics, remember_turn
from core.config import BotSettings
from core.image_status import ImageEvent, ImageTrace, current_image_trace
from engines import assistant_db
from engines.game_wiki.evidence import Evidence


class ImageFollowup(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.channel = NS(id=41, fetch_message=AsyncMock())
        author = NS(id=67, bot=False)
        now = datetime.now(timezone.utc)
        data = io.BytesIO()
        Image.new("RGB", (64, 32)).save(data, format="PNG")
        self.read = AsyncMock(return_value=data.getvalue())
        self.target = NS(channel=self.channel, author=author, id=1, created_at=now-timedelta(minutes=2),
                         clean_content="D3 冰箱玩家，18 次強化", jump_url="https://discord.com/channels/7/41/1",
                         attachments=[NS(content_type="image/png", filename="x.png", size=data.tell(), read=self.read)])
        self.msg = NS(channel=self.channel, author=author, id=2, created_at=now, clean_content="看這張圖的數值",
                      attachments=[], reference=NS(channel_id=41, message_id=1, resolved=self.target))
        self.turns = [types.Content(role="user", parts=[types.Part.from_text(text=self.msg.clean_content)])]
        self.log, self.trace = TurnLog(), ImageTrace()
        self.addCleanup(current_turn.reset, current_turn.set(self.log))
        self.addCleanup(current_image_trace.reset, current_image_trace.set(self.trace))
        self.addCleanup(_OCR_CACHE.clear)
        self.settings = BotSettings("example", "test", "tok", "key", 41)
        self.enterContext(patch("core.chat.prompts.resolve_channel_policy", return_value={"enable_wiki": True}))

    async def generate(self):
        return await prepare_and_generate_chat_response(
            None, self.settings, self.msg, self.turns, None, 0.7, "日常群聊"
        )

    async def test_reference_and_ocr_cache(self):
        await _append_referenced_image(self.msg, [], self.turns, None, None, 3)
        self.assertEqual(len(_extract_current_image_parts(self.msg, self.turns)), 1)
        self.assertEqual(self.log.prior_question, self.target.clean_content)
        with (
            patch("engines.game_wiki_engine.extract_image_text_pass1", AsyncMock(return_value="力量提升")) as read,
            patch("core.chat.prompts.build_verified_answer", return_value="合計 18 次") as local,
        ):
            for _ in range(2):
                self.assertEqual(await self.generate(), ("合計 18 次", "local:wiki"))
            local.assert_called_with(self.msg.clean_content, self.target.clean_content, "力量提升")
            self.assertEqual(self.log.ocr, "cached")
            self.msg.author = NS(id=68)
            await self.generate()
            self.assertEqual(read.await_count, 2)

    async def test_denied_missing_and_implicit(self):
        self.msg.reference.channel_id = 99
        await _append_referenced_image(self.msg, [self.target], self.turns, None, None, 3)
        self.msg.reference = None
        await _append_referenced_image(self.msg, [self.target], self.turns, self.msg.created_at, None, 3)
        self.target.author = NS(id=99)
        await _append_referenced_image(self.msg, [self.target], self.turns, None, None, 3)
        self.read.assert_not_awaited()
        self.assertIn("沒有讀到", (await self.generate())[0])
        self.target.author = self.msg.author
        await _append_referenced_image(self.msg, [self.target], self.turns, None, None, 3)
        self.read.assert_awaited_once()

    async def test_empty_ocr_does_not_invent_a_build(self):
        await _append_referenced_image(self.msg, [], self.turns, None, None, 3)
        with (
            patch("engines.game_wiki_engine.extract_image_text_pass1", AsyncMock(return_value="")),
            patch("core.chat.prompts.build_verified_answer", return_value="") as local,
        ):
            self.assertIn("未能辨識", (await self.generate())[0])
            local.return_value = "已知卡片"
            self.assertIn("僅依 Wiki 資料回答。\n已知卡片", (await self.generate())[0])
        self.assertFalse(_OCR_CACHE)

    async def test_decode_error_skips_generation(self):
        self.trace.events.append(ImageEvent(reason="超過安全尺寸"))
        self.assertIn("超過安全尺寸", (await self.generate())[0])

    def test_diagnostics_scoped_local_only_and_cascade(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(assistant_db, "DB_DIR", Path(tmp)):
            path = assistant_db.get_db_path()
            self.log.reply_url = "https://discord.com/channels/7/41/3"
            self.trace.events.append(ImageEvent(8638, 4678, "tiled"))
            remember_turn(path, self.msg, self.log, self.trace, Evidence(), "診斷專用")
            for scope in [(path, 41, 68), (path, 42, 67), ("other.db", 41, 67)]:
                self.assertFalse(recent_diagnostics(*scope))
            fid, status = assistant_db.add_feedback_report("卡片錯誤", channel_id=41, reporter_id=67)
            self.assertEqual(status, "created")
            with assistant_db.get_conn() as conn:
                saved = conn.execute("SELECT snapshots FROM feedback_diagnostics WHERE report_id=?", (fid,)).fetchone()
                self.assertEqual(json.loads(saved[0])[0]["images"][0]["width"], 8638)
            self.assertNotIn("診斷專用", str(assistant_db.get_feedback_report(fid)))
            self.assertTrue(assistant_db.delete_feedback_report(fid))
            with assistant_db.get_conn() as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM feedback_diagnostics").fetchone()[0], 0)
