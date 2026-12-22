import unittest
from unittest.mock import patch

import httpx
from google.genai import types

from core import llm_client, video_qos
from core.config import BotSettings
from core.llm_profiles import ModelProfile


class BackgroundTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = BotSettings(
            env_file="", bot_instance_name="isolated", discord_bot_token="", gemini_api_key="",
            target_channel_id=1, primary_model="test-primary", openai_api_key="fake-key",
        )
        self.profile = ModelProfile("test-primary", "test", "openai_compat", "model/one",
                                    base_url="https://example.invalid/prefix/v1")
        self.requests = []
        self.status = 200
        self.body = "llamacpp:requests_processing 0\nllamacpp:requests_deferred 0\n"

        def handle(request):
            self.requests.append(request)
            if request.method == "GET":
                return httpx.Response(self.status, text=self.body)
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

        original = httpx.AsyncClient
        self.enterContext(patch.object(httpx, "AsyncClient", side_effect=lambda **kw: original(
            transport=httpx.MockTransport(handle), **kw,
        )))
        self.enterContext(patch.object(video_qos, "resolve_model_profile", return_value=self.profile))
        self.enterContext(patch.object(llm_client, "load_all_profiles", return_value={"test-primary": self.profile}))
        self.enterContext(patch.object(llm_client, "_record_telemetry_safe"))

    async def request(self):
        return await video_qos.generate_background(
            client=None, settings=self.settings, context_label="test",
            contents=[types.Content(role="user", parts=[types.Part.from_text(text="hello")])],
            config=types.GenerateContentConfig(),
        )

    async def test_idle_uses_primary_only_and_disables_router_autoload(self):
        response, model = await self.request()
        self.assertEqual((response.text, model), ("OK", "test-primary"))
        check, completion = self.requests
        self.assertEqual(check.url.path, "/prefix/metrics")
        self.assertEqual(check.url.params["model"], "model/one")
        self.assertEqual(completion.url.path, "/prefix/v1/chat/completions")
        for request in self.requests:
            self.assertEqual(request.url.params["autoload"], "false")
            self.assertEqual(request.headers["authorization"], "Bearer fake-key")

    async def test_preparation_defers_on_busy_or_unknown_load(self):
        for status, body in (
            (200, "llamacpp:requests_deferred 1"), (200, "llamacpp:requests_processing 1"),
            (200, "llamacpp:requests_processing 0"), (200, "llamacpp:requests_deferred NaN"),
            (200, "x" * 140000), (404, ""), (501, ""), (429, ""), (503, ""), (403, ""),
        ):
            self.status, self.body = status, body
            with self.subTest(status=status), self.assertRaises(video_qos.BackgroundUnavailable):
                await self.request()
        self.assertTrue(all(r.method == "GET" for r in self.requests))

    async def test_paused_or_foreground_prevents_any_endpoint_contact(self):
        queue = video_qos.video_queue()
        with queue.chatting(), self.assertRaises(video_qos.BackgroundUnavailable):
            await self.request()
        queue.set_paused(True)
        with self.assertRaises(video_qos.BackgroundUnavailable):
            await self.request()
        self.assertEqual(self.requests, [])
