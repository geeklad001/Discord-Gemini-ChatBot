import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from core import media, media_web
from engines import video_engine


class MediaWebTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.responses = []

        def handle(request):
            self.calls.append(request)
            return self.responses.pop(0)

        self.enterContext(patch.object(media_web, "public_http_client", side_effect=lambda **kw:
            httpx.AsyncClient(transport=httpx.MockTransport(handle), **kw)))
        self.dns = self.enterContext(patch.object(media_web.socket, "getaddrinfo", return_value=[
            (2, 1, 6, "", ("93.184.216.34", 443)),
        ]))

    async def test_each_hop_pins_public_ip_and_preserves_tls_identity(self):
        self.dns.side_effect = [
            [(2, 1, 6, "", ("93.184.216.34", 443))],
            [(2, 1, 6, "", ("93.184.216.35", 9443))],
        ]
        self.responses.extend([
            httpx.Response(302, headers={"Location": "https://cdn.example.com:9443/new"}),
            httpx.Response(200, headers={"Content-Type": "text/html; charset=UTF-8"},
                           text="before<script>ignored</script>after"),
        ])
        result = await media.fetch_url_preview("https://example.com/test")
        self.assertIn("before after", result)
        self.assertIn("untrusted_web_preview", result)
        self.assertEqual(self.dns.call_count, 2)
        self.assertEqual([str(r.url) for r in self.calls], [
            "https://93.184.216.34/test", "https://93.184.216.35:9443/new",
        ])
        self.assertEqual(self.calls[1].headers["host"], "cdn.example.com:9443")
        self.assertEqual(self.calls[1].extensions["sni_hostname"], "cdn.example.com")

    async def test_same_host_redirect_rechecks_dns_and_rejects_mixed_answers(self):
        self.dns.side_effect = [
            [(2, 1, 6, "", ("93.184.216.34", 443))],
            [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("10.0.0.1", 443))],
        ]
        self.responses.append(httpx.Response(302, headers={"Location": "/redirect"}))
        self.assertEqual(await media.fetch_url_preview("https://example.com/test"), "")
        self.assertEqual(self.dns.call_count, 2)
        self.assertEqual(len(self.calls), 1)

    async def test_exact_preview_mime_allowlist(self):
        for mime, accepted in (("", False), ("application/octet-stream; name=json", False),
                               ("application/jsonp", False), ("application/xml", False),
                               ("image/png", False), ("application/json", True),
                               ("application/xhtml+xml", True), ("TEXT/PLAIN; charset=UTF-8", True)):
            with self.subTest(mime=mime):
                self.responses.append(httpx.Response(200, headers={"Content-Type": mime}, content=b"hello"))
                result = await media.fetch_url_preview("https://example.com/text")
                self.assertEqual("hello" in result, accepted)

    async def test_attachment_webm_audio_respects_channel_policy(self):
        clip = SimpleNamespace(filename="record.webm", content_type="Audio/WebM; codecs=opus",
                               size=3, read=AsyncMock(return_value=b"abc"))
        msg = SimpleNamespace(content="", clean_content="", attachments=[clip])
        self.assertFalse(video_engine.is_video_attachment(clip))
        self.assertEqual(await media.build_current_message_media_parts(msg, enable_audio=False), [])
        clip.read.assert_not_awaited()
        parts = await media.build_current_message_media_parts(msg, enable_audio=True)
        self.assertEqual(parts[0].inline_data.mime_type, "audio/webm")
        clip.content_type = "video/webm; codecs=vp9"
        self.assertTrue(video_engine.is_video_attachment(clip))
        self.assertEqual(video_engine.get_video_mime_type(clip), "video/webm")

    async def test_preview_truncates_but_oversized_images_are_rejected(self):
        data = b"a" * (256 * 1024 + 1)
        self.responses.append(httpx.Response(200, headers={"Content-Type": "text/plain"}, content=data))
        self.responses.append(httpx.Response(200, headers={"Content-Type": "image/png"}, content=data))
        async with media_web.public_http_client(timeout=2, headers={}) as client:
            result = await media_web._safe_stream_get(
                client, "https://example.com/", 256 * 1024, abort_if_exceeds=False,
                allowed_content_types=("text/",),
            )
            self.assertEqual(result[3], data[:-1])
            self.assertIsNone(await media_web._safe_stream_get(client, "https://example.com/", 256 * 1024))
