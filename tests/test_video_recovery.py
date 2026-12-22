import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from google.genai import types

from core import llm_client, media
from core.llm_profiles import ModelProfile
from core.openai_adapter import OpenAICompatHTTPError


class VideoRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_unlisted_video_never_sent_as_uri(self):
        link = "https://youtu.be/abcdefghijk"
        msg = SimpleNamespace(content=link, clean_content=link, attachments=[], embeds=[], stickers=[])
        info = dict(success=True, is_live=False, duration_sec=11, title="clip", is_unlisted=True)
        with (
            patch.object(media.video_engine, "fetch_youtube_video_info", return_value=info),
            patch.object(media.youtube_clip, "download_clip", return_value=b"test") as download,
            patch.object(media.video_frames, "probe_duration", return_value=10.7) as probe,
        ):
            parts = await media.build_current_message_media_parts(msg)
            self.assertEqual(parts[0].inline_data.data, b"test")
            self.assertIsNone(parts[0].file_data)
            probe.return_value = 1000
            rejected = await media.build_current_message_media_parts(msg)
            self.assertFalse(any(p.file_data or p.inline_data for p in rejected))
            info["duration_sec"] = 5000
            download.reset_mock()
            await media.build_current_message_media_parts(msg)
            download.assert_not_called()

    async def test_retry_only_explicit_model_load_failure_on_tool_free_video(self):
        p = ModelProfile("local", "local", "openai_compat", "muse-glimmer-1.5-30b-int4")
        for status, message, video, retry in (
            (500, "model name=glimmer failed to load", True, True),
            (503, "model failed to load", True, True),
            (500, "inference failed", True, False),
            (403, "failed to load", True, False),
            (500, "model failed to load", False, False),
        ):
            with (
                self.subTest(status=status, message=message, video=video),
                patch.object(llm_client, "load_all_profiles", return_value={}),
                patch.object(llm_client, "resolve_model_profile", return_value=p),
                patch.object(llm_client, "_record_telemetry_safe"),
                patch.object(llm_client.asyncio, "sleep", new=AsyncMock()),
                patch.object(llm_client, "generate_openai_compat", side_effect=[
                    OpenAICompatHTTPError(status, message), SimpleNamespace(text="ok")
                ]) as gen,
            ):
                request = llm_client.generate_with_fallback(
                    None, ["local"], [types.Content(role="user", parts=[types.Part.from_text(text="hello")])],
                    types.GenerateContentConfig(), video_inference=video, use_cooldown=False,
                )
                if retry:
                    self.assertEqual((await request)[0].text, "ok")
                    self.assertEqual(gen.await_count, 2)
                else:
                    with self.assertRaises(OpenAICompatHTTPError):
                        await request
                    self.assertEqual(gen.await_count, 1)
