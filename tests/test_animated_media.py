import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image

from core.media import convert_image_or_gif_for_gemini, fetch_custom_emojis_stickers_and_gifs


class AnimatedMediaConversionTests(unittest.TestCase):
    @staticmethod
    def _animation(fmt: str, count: int = 36) -> bytes:
        frames = [Image.new("RGBA", (64, 40), (idx * 6 % 256, idx * 3 % 256, 90, 255)) for idx in range(count)]
        out = io.BytesIO()
        frames[0].save(
            out,
            format=fmt,
            save_all=True,
            append_images=frames[1:],
            duration=[40 + (idx % 5) * 30 for idx in range(count)],
            loop=0,
        )
        return out.getvalue()

    def test_gif_becomes_bounded_labeled_grid_with_adaptive_samples(self):
        converted, mime, animated = convert_image_or_gif_for_gemini(
            self._animation("GIF"), "image/gif", "sample.gif"
        )
        self.assertTrue(animated)
        self.assertEqual(mime, "image/png")
        with Image.open(io.BytesIO(converted)) as grid:
            self.assertLessEqual(grid.width, 1100)
            self.assertLessEqual(grid.height, 1600)
            # 36 input frames over about 3.8 seconds should select more than three
            # samples; the compact four-column grid encodes the sample count by rows.
            self.assertGreater(grid.height, 2 * 250)

    def test_apng_uses_same_animated_conversion(self):
        converted, mime, animated = convert_image_or_gif_for_gemini(
            self._animation("PNG", count=12), "image/png", "sample.png"
        )
        self.assertTrue(animated)
        self.assertEqual(mime, "image/png")
        with Image.open(io.BytesIO(converted)) as grid:
            self.assertGreater(grid.width, 64)

    def test_static_png_keeps_original_bytes_and_tuple_contract(self):
        out = io.BytesIO()
        Image.new("RGB", (20, 12), "red").save(out, format="PNG")
        converted, mime, animated = convert_image_or_gif_for_gemini(out.getvalue(), "image/png", "still.png")
        self.assertEqual((converted, mime, animated), (out.getvalue(), "image/png", False))


class EmbeddedMediaSelectionTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _embed(url: str, image_url: str = "") -> SimpleNamespace:
        return SimpleNamespace(
            url=url,
            image=SimpleNamespace(url=image_url) if image_url else None,
            thumbnail=None,
        )

    async def test_youtube_preview_thumbnail_is_skipped(self):
        message = SimpleNamespace(
            content="https://youtu.be/abcdefghijk",
            stickers=[],
            embeds=[self._embed("https://www.youtube.com/watch?v=abcdefghijk", "https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg")],
        )
        with patch("core.media._safe_stream_get", new=AsyncMock()) as fetch:
            visual_items, notes = await fetch_custom_emojis_stickers_and_gifs(message)
        self.assertEqual(visual_items, [])
        self.assertEqual(notes, [])
        fetch.assert_not_awaited()

    async def test_skipping_youtube_thumbnail_preserves_unrelated_image_embed(self):
        image_bytes = io.BytesIO()
        Image.new("RGB", (24, 16), "blue").save(image_bytes, format="PNG")
        message = SimpleNamespace(
            content="https://www.youtube.com/watch?v=abcdefghijk",
            stickers=[],
            embeds=[
                self._embed("https://www.youtube.com/watch?v=abcdefghijk", "https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg"),
                self._embed("", "https://cdn.example.test/user-image.png"),
            ],
        )
        fetch = AsyncMock(return_value=(200, "https://cdn.example.test/user-image.png", {"content-type": "image/png"}, image_bytes.getvalue()))
        with patch("core.media._safe_stream_get", new=fetch):
            visual_items, _ = await fetch_custom_emojis_stickers_and_gifs(message)
        fetch.assert_awaited_once()
        self.assertEqual(fetch.await_args.args[1], "https://cdn.example.test/user-image.png")
        self.assertEqual(len(visual_items), 1)
        self.assertEqual(visual_items[0][0], "分享圖片")


if __name__ == "__main__":
    unittest.main()
