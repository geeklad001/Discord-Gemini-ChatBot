"""Reproduce Feedback #17 without retaining a user's Discord attachment."""
import asyncio
import io
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw

from core import media, media_images
from core.image_status import ImageTrace, current_image_trace


def png(width=32, height=32):
    with Image.new("L", (width, height)) as img:
        draw = ImageDraw.Draw(img)
        draw.rectangle((width // 2, 0, width, height // 2), fill=80)
        draw.rectangle((0, height // 2, width // 2, height), fill=160)
        draw.rectangle((width // 2, height // 2, width, height), fill=240)
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()


def attachment(data):
    return NS(filename="untrusted.png", size=len(data), content_type="image/png",
              read=AsyncMock(return_value=data))


def message(*files, channel=2, author=3, guild=1):
    return NS(guild=NS(id=guild), channel=NS(id=channel), author=NS(id=author),
              attachments=list(files), content="", clean_content="")


class AttachmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.trace = ImageTrace()
        token = current_image_trace.set(self.trace)
        self.addCleanup(current_image_trace.reset, token)
        self.enterContext(patch.dict(media_images._cache, clear=True))

    async def test_feedback_17_overview_and_quadrants_with_reply_reuse(self):
        raw = await asyncio.to_thread(png, 8638, 4678)
        msg = message(attachment(raw))
        parts = await media.build_current_message_media_parts(msg)
        self.assertFalse(self.trace.failed)
        event = self.trace.events[0]
        self.assertEqual((event.status, event.width, event.height), ("tiled", 8638, 4678))
        self.assertIn("重疊", parts[0].text)
        self.assertEqual(len(parts), 6)
        for part, expected in zip(parts[1:], [None, 0, 80, 160, 240], strict=True):
            with Image.open(io.BytesIO(part.inline_data.data)) as frame:
                self.assertLessEqual(max(frame.size), 1536)
                if expected is not None:
                    value = frame.getpixel((frame.width // 2, frame.height // 2))[0]
                    self.assertAlmostEqual(value, expected, delta=2)
        with patch.object(media_images, "_decode", side_effect=AssertionError("unexpected decode")):
            reply = await media.build_image_attachment_parts(msg)
        self.assertEqual(len(reply), 6)
        self.assertTrue(self.trace.events[-1].cached)
        self.assertEqual(self.trace.events[-1].digest, event.digest)

    async def test_scope_cache_and_expiry(self):
        item = attachment(png())
        for kwargs in [{}, {}, {"author": 8}, {"channel": 9}, {"guild": 7}]:
            await media.build_image_attachment_parts(message(item, **kwargs))
        self.assertEqual([e.cached for e in self.trace.events], [False, True, False, False, False])
        with patch.object(media_images, "_CACHE_SECONDS", 0):
            self.assertFalse(media_images.prepare_image(png(33, 33), (1, 2, 3)).event.cached)
            self.assertFalse(media_images.prepare_image(png(33, 33), (1, 2, 3)).event.cached)

    async def test_failures_never_forward_raw_data(self):
        oversize = attachment(b"x")
        oversize.size = media.MAX_IMAGE_ATTACHMENT_BYTES + 1
        truncated = attachment(png()[:48])
        unreadable = attachment(b"x")
        unreadable.read.side_effect = OSError("cdn")
        fake_size = attachment(b"x" * (media.MAX_IMAGE_ATTACHMENT_BYTES + 1))
        fake_size.size = 1
        extreme = attachment(png(10_001, 2))
        parts = await media.build_image_attachment_parts(message(oversize, truncated, unreadable, fake_size, extreme))
        oversize.read.assert_not_awaited()
        self.assertTrue(self.trace.failed)
        self.assertEqual(len(self.trace.events), 5)
        self.assertTrue(all(event.status == "failed" for event in self.trace.events))
        self.assertEqual(len(parts), 1)
        self.assertIn(self.trace.failure_message, parts[0].text)
        self.assertIn("安全尺寸", parts[0].text)
        self.assertNotIn("untrusted.png", parts[0].text)
        self.assertEqual(media_images.convert_image_or_gif_for_gemini(b"broken", "image/png"), (None, "", False))

    async def test_large_animation_is_not_treated_as_a_still_image(self):
        frame = Image.new("L", (8300, 4), 255)
        out = io.BytesIO()
        frame.save(out, format="PNG", save_all=True, append_images=[Image.new("L", frame.size)])
        result = media_images.prepare_image(out.getvalue(), None)
        self.assertFalse(result.views)
        self.assertIn("動圖", result.event.reason)

    async def test_large_transparent_art_does_not_reveal_hidden_pixels(self):
        src = Image.new("RGBA", (8300, 200), (255, 0, 0, 0))
        data = io.BytesIO()
        src.save(data, format="PNG")
        resized, mime, animated = media.convert_image_or_gif_for_gemini(data.getvalue(), "image/png")
        self.assertEqual((mime, animated), ("image/jpeg", False))
        with Image.open(io.BytesIO(resized)) as view:
            self.assertEqual(view.getpixel((0, 0)), (255, 255, 255))

    async def test_reference_ignores_other_files_and_links(self):
        video = NS(filename="private.mp4", content_type="video/mp4", read=AsyncMock())
        msg = message(video, attachment(png()))
        msg.content = msg.clean_content = "https://example.org/anything"
        parts = await media.build_image_attachment_parts(msg)
        self.assertEqual(len(parts), 1)
        video.read.assert_not_awaited()
        self.assertTrue(parts[0].inline_data)
