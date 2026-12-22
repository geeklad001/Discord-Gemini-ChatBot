import logging
import sys
import unittest
from types import ModuleType
from unittest.mock import AsyncMock, patch

from engines import youtube_clip


class YoutubeClipTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_noncanonical_id_before_extraction(self):
        with patch("engines.youtube_clip._extract_progressive_format") as extract:
            with self.assertRaises(ValueError):
                await youtube_clip.download_clip("https://youtu.be/dQw4w9WgXcQ", max_bytes=100)
        extract.assert_not_called()

    async def test_rejects_invalid_byte_limit(self):
        with patch("engines.youtube_clip._extract_progressive_format") as extract:
            with self.assertRaises(ValueError):
                await youtube_clip.download_clip("dQw4w9WgXcQ", max_bytes=0)
        extract.assert_not_called()

    async def test_selects_format_then_downloads_with_limit(self):
        selected = {"url": "https://r1.googlevideo.com/videoplayback?x=1"}
        with (
            patch("engines.youtube_clip._extract_progressive_format", return_value=selected) as extract,
            patch("engines.youtube_clip._download_url", new=AsyncMock(return_value=b"clip")) as download,
        ):
            result = await youtube_clip.download_clip("dQw4w9WgXcQ", max_bytes=512)
        self.assertEqual(result, b"clip")
        extract.assert_called_once_with("dQw4w9WgXcQ", 512)
        download.assert_awaited_once_with(selected["url"], 512)

    async def test_rejects_non_googlevideo_or_non_https_urls(self):
        for url in (
            "http://r1.googlevideo.com/video",
            "https://googlevideo.com.evil.example/video",
            "https://127.0.0.1/video",
        ):
            with self.subTest(url=url):
                self.assertFalse(youtube_clip._googlevideo_url(url))

    def test_httpx_log_redacts_signed_googlevideo_url_only(self):
        self.assertTrue(any(
            isinstance(item, youtube_clip._GooglevideoLogRedactor)
            for item in logging.getLogger("httpx").filters
        ))
        signed = "https://r1.googlevideo.com/videoplayback/secret-path?sig=private-token"
        record = logging.LogRecord(
            "httpx", logging.INFO, __file__, 1, "HTTP Request: %s %s %s",
            ("GET", youtube_clip.httpx.URL(signed), "200 OK"), None,
        )
        self.assertTrue(youtube_clip._GooglevideoLogRedactor().filter(record))
        rendered = record.getMessage()
        self.assertIn("https://r1.googlevideo.com/<redacted>", rendered)
        self.assertNotIn("secret-path", rendered)
        self.assertNotIn("private-token", rendered)

        other = logging.LogRecord(
            "httpx", logging.INFO, __file__, 1, "HTTP Request: %s",
            ("https://cdn.example.org/path?key=keep",), None,
        )
        youtube_clip._GooglevideoLogRedactor().filter(other)
        self.assertIn("https://cdn.example.org/path?key=keep", other.getMessage())

    def test_yt_dlp_uses_quiet_url_safe_logger(self):
        captured = {}

        class FakeYoutubeDL:
            def __init__(self, options):
                captured["options"] = options

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, _url, download=False):
                self.assert_download = download
                return {
                    "formats": [{
                        "url": "https://r1.googlevideo.com/video?sig=hidden",
                        "protocol": "https",
                        "vcodec": "avc1",
                        "height": 360,
                        "tbr": 300,
                        "filesize": 100,
                    }]
                }

        fake_module = ModuleType("yt_dlp")
        fake_module.YoutubeDL = FakeYoutubeDL
        with patch.dict(sys.modules, {"yt_dlp": fake_module}):
            selected = youtube_clip._extract_progressive_format("dQw4w9WgXcQ", 200)
        self.assertIn("googlevideo.com", selected["url"])
        logger = captured["options"]["logger"]
        self.assertIsInstance(logger, youtube_clip._QuietYtDlpLogger)
        for method in (logger.debug, logger.info, logger.warning, logger.error):
            method("signed URL https://r1.googlevideo.com/video?sig=hidden")


    async def test_range_reassembly_and_oversize_rejection(self):
        import httpx

        class Body(httpx.AsyncByteStream):
            def __init__(self, payload):
                self.payload = payload

            async def __aiter__(self):
                yield self.payload

        data = bytes(1024 * 1024) + b"tail"
        requests = []

        def serve(request):
            span = request.headers["range"].split("=")[1]
            requests.append(span)
            start, end = map(int, span.split("-"))
            stop = min(end + 1, len(data))
            return httpx.Response(206, headers={"Content-Range": f"bytes {start}-{stop-1}/{len(data)}"},
                                  stream=Body(data[start:stop]))

        for cap in (len(data), 1024):
            client = httpx.AsyncClient(transport=httpx.MockTransport(serve))
            with (
                patch.object(youtube_clip, "_public_googlevideo_host", return_value=True),
                patch.object(youtube_clip.httpx, "AsyncClient", return_value=client),
            ):
                get = youtube_clip._download_url("https://r1.googlevideo.com/video", cap)
                if cap == len(data):
                    self.assertEqual(await get, data)
                    self.assertEqual(requests, ["0-1048575", "1048576-1048579"])
                else:
                    with self.assertRaises(ValueError):
                        await get


if __name__ == "__main__":
    unittest.main()
