"""Exercise the authenticated browser API and its F5 connection without a model."""
import base64
import io
import json
import tempfile
import unittest
import wave
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from services.voice_studio import Studio, build_app


class StudioBrowserTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        with io.BytesIO() as output:
            with wave.open(output, "wb") as wav:
                wav.setparams((1, 2, 24000, 0, "NONE", ""))
                wav.writeframes(bytes(4800))
            self.wav = output.getvalue()
        (self.root / "presets8").mkdir()
        (self.root / "presets8/v.wav").write_bytes(self.wav)
        (self.root / "clone.wav").write_bytes(self.wav)
        self.records = {
            "v": dict(public=True, prompt_audio="presets8/v.wav", prompt_text="hidden prompt"),
            "u_42_s1": dict(public=False, managed=True, owner_user_id="42", allowed_users=["42"],
                             prompt_audio="clone.wav", prompt_text="hidden prompt"),
            "bad": dict(public=True, prompt_audio="../bad.wav"),
        }
        self.index = self.root / "voices.json"
        self.index.write_text(json.dumps({"voices": self.records}), encoding="utf8")
        self.busy = False
        self.forms = []

        async def backend(request):
            if request.path == "/":
                return web.json_response(dict(engine="f5tts", studio_supported=True, studio_busy=self.busy))
            if request.headers.get("X-TTS-Admin-Token") != "test-only":
                raise web.HTTPForbidden()
            if request.path == "/voices":
                return web.json_response({"voices": []})
            self.forms.append(dict(await request.post()))
            if request.path == "/tts_by_voice":
                return web.Response(body=self.wav, content_type="audio/wav")
            return web.json_response({"status": "updated"})

        app = web.Application()
        app.router.add_route("*", "/{rest:.*}", backend)
        api = TestServer(app)
        await api.start_server()
        self.addAsyncCleanup(api.close)
        self.studio = Studio(self.root, api.port, "test-only")
        self.client = TestClient(TestServer(build_app(self.studio)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.headers = {"Authorization": f"Bearer {self.studio.key}", "Origin": str(self.client.make_url("/")).rstrip("/")}
        self.params = dict(text="測試", speed=1, steps=16, seed=17, pitch=0, intensity=50, effect="none", taiwan=True, asr=False)

    async def post(self, action, body, code=200):
        reply = await self.client.post("/api/" + action, headers=self.headers, json=body)
        self.assertEqual(reply.status, code, await reply.read() if reply.status != code else b"")
        return reply

    async def entries(self):
        data = await (await self.post("catalog", {})).json()
        self.assertTrue(data["ready"])
        self.assertNotIn("hidden prompt", str(data))
        self.assertNotIn(self.studio.key, str(data))
        self.assertTrue(data["voices"][2]["issues"])
        return [dict(id=v["id"], revision=v["revision"]) for v in data["voices"]]

    async def test_guard_and_assets(self):
        for asset in ("/", "/style.css", "/app.js"):
            response = await self.client.get(asset)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        for field in ("Authorization", "Origin", "Host"):
            reply = await self.client.post("/api/catalog", headers={**self.headers, field: "other"}, json={})
            self.assertEqual(reply.status, 403)

    async def test_reference_and_render(self):
        preset, private, bad = await self.entries()
        self.assertEqual(await (await self.post("reference", preset)).read(), self.wav)
        await self.post("reference", private, 403)
        await self.post("reference", bad, 409)
        await self.post("render", dict(private, user_id="42", **self.params), 403)
        await self.post("render", {**preset, **self.params, "speed": True}, 400)
        self.busy = True
        await self.post("render", dict(preset, **self.params), 503)
        self.assertFalse(self.forms)
        self.busy = False
        clip = await (await self.post("render", dict(preset, **self.params))).json()
        self.assertEqual(base64.b64decode(clip["audio"]), self.wav)
        self.assertTrue(clip["flags"])
        self.assertEqual(self.forms[0]["studio_revision"], preset["revision"])
        self.assertNotIn("user_id", self.forms[0])

    async def test_visibility_and_stale_selection(self):
        preset, private, _ = await self.entries()
        await self.post("visibility", dict(preset, public=False), 403)
        await self.post("visibility", dict(private, public=True))
        self.assertEqual(self.forms, [{"expected_revision": private["revision"], "public": "true"}])
        self.index.write_text(json.dumps({"voices": self.records}), encoding="utf8")
        (self.root / "clone.wav").write_bytes(self.wav + b"\x00")
        await self.post("visibility", dict(private, public=True), 409)
