"""On-demand, loopback-only developer console. Run with python -m services.voice_studio."""
from __future__ import annotations

import asyncio
import base64
import ctypes
import hashlib
import json
import math
import os
import secrets
import time
import wave
import webbrowser
from pathlib import Path

import aiohttp
from aiohttp import web
from dotenv import load_dotenv

from engines.tts.catalog import MANAGED_VOICE_ID_RE
from engines.tts.effects import EFFECTS
from services.voice_metrics import inspect_clip, process_clip, transcribe_clip

ROOT = Path(__file__).resolve().parents[1]
WEB = Path(__file__).with_name("studio_web")
SAMPLES = [
    "妖貓妖貓妖貓", "垃圾車來了", "剛才銀行的行員打電話給我。", "Discord 的 Bot 今天更新了。",
    "明天早上 8:30 在 2 樓集合。", "好。", "這份研究在比較不同的材質。",
    "我把背包放在門口，回到房間找了一會兒，才想起鑰匙還放在昨天那件外套的口袋裡。",
]
MAX_AUDIO = 8 * 1024 * 1024


class StudioError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def number(value, low, high, *, integer=True):
    return (type(value) is int or (not integer and type(value) is float and math.isfinite(value))) and low <= value <= high


def read_catalog(folder: Path, default_steps: int) -> dict:
    """Include malformed entries for diagnosis. Never expose a path or transcript."""
    index = folder / "voices.json"
    if not index.is_file():
        return {}
    stamp = index.stat().st_mtime_ns
    voices = json.loads(index.read_text("utf-8-sig"))["voices"]
    if not isinstance(voices, dict) or stamp != index.stat().st_mtime_ns:
        raise StudioError(409, "聲線清單正在更新或格式有誤，請重新整理。")
    result = {}
    for key, fields in voices.items():
        entry = fields if isinstance(fields, dict) else {}
        issues = []
        public = entry.get("public") is True
        managed = bool(entry.get("managed") or MANAGED_VOICE_ID_RE.fullmatch(key))
        path = folder / str(entry.get("prompt_audio") or "")
        revision = ""
        seconds = None
        try:
            path = path.resolve(strict=True)
            if not path.is_relative_to(folder) or not path.is_file() or path.suffix.lower() != ".wav":
                raise ValueError
            stat = path.stat()
            if not 0 < stat.st_size <= MAX_AUDIO:
                raise ValueError
            with wave.open(str(path), "rb") as f:
                seconds = round(f.getnframes() / f.getframerate(), 3)
            if seconds <= 0:
                raise ValueError
            # Same identity as VoiceCatalog._revision_unlocked, including catalog changes.
            raw = f"repeat-v1:{stamp}:{stat.st_mtime_ns}:{stat.st_size}:{stat.st_ino}"
            revision = hashlib.sha256(raw.encode()).hexdigest()
        except (OSError, ValueError, RuntimeError, EOFError, wave.Error):
            issues.append("參考音檔缺失、格式有誤或路徑無效")
        if not str(entry.get("prompt_text") or "").strip():
            issues.append("缺少參考逐字稿")
        params = {"speed": entry.get("speed", 1), "steps": entry.get("nfe_step") or default_steps,
                  "seed": entry.get("seed", 1234)}
        for name, low, high, fallback in (("speed", .7, 1.5, 1), ("steps", 8, 64, 32), ("seed", 0, 2147483647, 1234)):
            if not number(params[name], low, high, integer=name != "speed"):
                issues.append(f"{name} 數值超出範圍")
                params[name] = fallback
        allowed = entry.get("allowed_users") or []
        info = dict(id=key, name=str(entry.get("name") or key), description=str(entry.get("description") or ""),
                    public=public, managed=managed, owner=str(entry.get("owner_user_id") or ""),
                    allowed=[str(uid) for uid in allowed] if isinstance(allowed, list) else [],
                    seconds=seconds, issues=issues, revision=revision, **params)
        result[key] = (info, path)
    return result


def validate_render(args: dict) -> dict:
    text = args.get("text")
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 200:
        raise StudioError(400, "請輸入 1 到 200 字的試聽文字。")
    for key, lower, upper in (("speed", .7, 1.5), ("steps", 8, 64), ("seed", 0, 2147483647),
                              ("intensity", 0, 100), ("pitch", -30, 30)):
        if not number(args.get(key), lower, upper, integer=key != "speed"):
            raise StudioError(400, f"請檢查 {key} 的設定。")
    if (not isinstance(args.get("effect"), str) or args["effect"] not in EFFECTS
            or type(args.get("taiwan")) is not bool or type(args.get("asr")) is not bool):
        raise StudioError(400, "音效、讀音或辨識設定無效。")
    return dict(voice_id=args["id"], studio="true", studio_revision=args["revision"], tts_text=text.strip(),
                speed=str(args["speed"]), seed=str(args["seed"]), nfe_step=str(args["steps"]),
                taiwan_readings=str(args["taiwan"]).lower())


class Studio:
    def __init__(self, folder: Path, port: int, token: str):
        self.folder = folder.resolve()
        self.f5 = f"http://127.0.0.1:{port}"
        self.headers = {"X-TTS-Admin-Token": token} if token else {}
        self.key = secrets.token_urlsafe(32)
        self.last_seen = time.monotonic()
        self.lock = asyncio.Lock()
        self.default_steps = 16

    async def request(self, path, form=None):
        headers = self.headers if path != "/" else {}
        timeout = aiohttp.ClientTimeout(total=120 if path == "/tts_by_voice" else 4)
        try:
            async with aiohttp.ClientSession(timeout=timeout, auto_decompress=False) as client:
                async with client.request("GET" if form is None else "POST", self.f5 + path, data=form,
                                          headers=headers, allow_redirects=False) as response:
                    if response.status != 200:
                        reason = {401: "管理權杖不符。", 403: "聲線未授權或管理權杖不符。",
                                  409: "聲線已更新，請重新整理。", 503: "F5 正忙，優先讓 Discord 使用。"}
                        raise StudioError(response.status if response.status >= 400 else 502,
                                          reason.get(response.status, "F5 無法處理這次要求。"))
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        if len(data) + len(chunk) > MAX_AUDIO:
                            raise StudioError(502, "F5 回應過大。")
                        data.extend(chunk)
                    if path == "/tts_by_voice":
                        return bytes(data)
                    result = json.loads(data)
                    if not isinstance(result, dict):
                        raise ValueError
                    return result
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            raise StudioError(502, "無法連線到本機 F5，請確認服務已啟動。") from exc

    async def health(self):
        info = await self.request("/")
        if info.get("engine") != "f5tts" or info.get("studio_supported") is not True:
            raise StudioError(409, "請在控制台重啟 F5，載入支援聲線中心的版本。")
        self.default_steps = info.get("nfe_step") or 16
        return info

    async def catalog(self):
        health = {}
        ready = False
        try:
            health = await self.health()
            await self.request("/voices")
            ready = True
            status = "F5 正在處理其他工作" if health.get("studio_busy") else "F5 已連線"
        except StudioError as exc:
            status = str(exc)
        records = await asyncio.to_thread(read_catalog, self.folder, self.default_steps)
        for data, _ in records.values():
            data["playable"] = ready and data["public"] and not data["issues"]
            data["can_change"] = bool(ready and data["managed"] and MANAGED_VOICE_ID_RE.fullmatch(data["id"])
                                      and data["revision"] and data["owner"] and (data["public"] or not data["issues"]))
        return dict(voices=[data for data, _ in records.values()], effects=EFFECTS, samples=SAMPLES,
                    ready=ready, status=status, vram=health.get("vram_allocated_gb"))

    def lookup(self, args, *, public=True):
        key = args.get("id")
        records = read_catalog(self.folder, self.default_steps)
        if not isinstance(key, str) or key not in records:
            raise StudioError(404, "找不到這個聲線。")
        voice, path = records[key]
        if public and not voice["public"]:
            raise StudioError(403, "私人聲線僅提供管理資訊。")
        if not voice["revision"] or voice["revision"] != args.get("revision"):
            raise StudioError(409, "聲線已更新或參考音無效，請重新整理。")
        return voice, path

    def reference(self, args):
        voice, path = self.lookup(args)
        if voice["managed"] or not path.is_relative_to(self.folder / "presets8"):
            raise StudioError(403, "僅開放正式預設的參考音。")
        with path.open("rb") as f:
            data = f.read(MAX_AUDIO + 1)
        if len(data) > MAX_AUDIO:
            raise StudioError(400, "音檔過大。")
        self.lookup(args)
        return data

    async def change_visibility(self, args):
        voice, _ = await asyncio.to_thread(self.lookup, args, public=False)
        key = voice["id"]
        if not (voice["managed"] and MANAGED_VOICE_ID_RE.fullmatch(key) and voice["owner"]):
            raise StudioError(403, "僅能管理託管的自訂聲線。")
        if type(args.get("public")) is not bool or args["public"] == voice["public"] or (args["public"] and voice["issues"]):
            raise StudioError(400, "公開設定無效。")
        await self.health()
        await self.request(f"/voices/{key}/visibility", {
            "public": str(args["public"]).lower(), "expected_revision": voice["revision"],
        })
        return {"ok": True}

    async def render(self, args):
        voice, _ = await asyncio.to_thread(self.lookup, args)
        if voice["issues"]:
            raise StudioError(409, "聲線資料不完整。")
        form = validate_render(args)
        if (await self.health()).get("studio_busy") or self.lock.locked():
            raise StudioError(503, "F5 正忙，請稍後試聽。")
        async with self.lock:
            start = time.monotonic()
            wav = await self.request("/tts_by_voice", form)
            try:
                wav = await process_clip(wav, effect=args["effect"], pitch=args["pitch"], intensity=args["intensity"])
                elapsed = round(time.monotonic() - start, 3)
                metrics = await asyncio.to_thread(inspect_clip, wav)
                asr = await transcribe_clip(wav, form["tts_text"]) if args["asr"] else {"flags": [], "transcript": None}
            except (OSError, RuntimeError, ValueError) as exc:
                raise StudioError(422, "無法處理音訊，請檢查 F5 和 FFmpeg。") from exc
            metrics["flags"].extend(asr["flags"])
            vram = (await self.health()).get("vram_allocated_gb")
            await asyncio.to_thread(self.lookup, args)
            return dict(audio=base64.b64encode(wav).decode("ascii"), elapsed=elapsed, transcript=asr["transcript"],
                        vram=vram, **metrics)


def build_app(studio: Studio) -> web.Application:
    @web.middleware
    async def guard(request, handler):
        expected_host = f"127.0.0.1:{request.transport.get_extra_info('sockname')[1]}"
        if request.host != expected_host:
            raise web.HTTPForbidden()
        if request.path.startswith("/api/"):
            auth = request.headers.get("Authorization", "")
            if (request.headers.get("Origin") != f"http://{expected_host}"
                    or not secrets.compare_digest(auth.encode(), f"Bearer {studio.key}".encode())):
                return web.json_response({"error": "工作階段已失效，請從控制台重新開啟。"}, status=403)
            if request.content_type != "application/json":
                raise web.HTTPUnsupportedMediaType()
            studio.last_seen = time.monotonic()
        try:
            response = await handler(request)
        except StudioError as exc:
            response = web.json_response({"error": str(exc)}, status=exc.status)
        except (OSError, KeyError, ValueError, TypeError):
            response = web.json_response({"error": "資料或檔案無法讀取，請重新整理。"}, status=400)
        response.headers.update({
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; media-src blob:; frame-ancestors 'none'; "
                                       "object-src 'none'; base-uri 'none'; form-action 'none'",
        })
        return response

    async def asset(request):
        path = request.path
        filename, mime = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
                          "/app.js": ("app.js", "application/javascript")}[path]
        return web.Response(body=(WEB / filename).read_bytes(), content_type=mime, charset="utf-8")

    async def call(request):
        args = await request.json()
        if not isinstance(args, dict):
            raise StudioError(400, "無效的請求。")
        action = request.match_info["action"]
        if action == "catalog":
            return web.json_response(await studio.catalog())
        if action == "reference":
            return web.Response(body=await asyncio.to_thread(studio.reference, args), content_type="audio/wav")
        if action == "visibility":
            return web.json_response(await studio.change_visibility(args))
        if action == "render":
            return web.json_response(await studio.render(args))
        return web.json_response({"ok": True})

    app = web.Application(middlewares=[guard], client_max_size=4096)
    for path in ("/", "/style.css", "/app.js"):
        app.router.add_get(path, asset)
    app.router.add_post("/api/{action:catalog|reference|visibility|render|ping}", call)
    return app


async def serve():
    load_dotenv(ROOT / Path(os.getenv("BOT_ENV_FILE") or ".env").name, override=False)
    folder = Path(os.getenv("F5_TTS_DATA_DIR") or ROOT / "data" / "tts_voices")
    studio = Studio(folder, int(os.getenv("F5_TTS_PORT") or "9880"), os.getenv("TTS_API_TOKEN", "").strip())
    runner = web.AppRunner(build_app(studio), access_log=None)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}/#{studio.key}"
        if not webbrowser.open(url, new=2):
            raise RuntimeError("無法開啟預設瀏覽器")
        while time.monotonic() - studio.last_seen < 180 or studio.lock.locked():
            await asyncio.sleep(10)
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(serve())
    except Exception:
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(None, "請檢查本機瀏覽器、安裝套件與 F5 連接埠設定。", "無法開啟聲線中心", 0x10)
        raise
