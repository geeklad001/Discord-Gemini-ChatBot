"""Low-priority inference shared by video batches and scheduled learning."""

import asyncio
import math
from contextlib import asynccontextmanager, contextmanager

import httpx

from core.config import BotSettings, use_runtime_settings
from core.llm_profiles import ModelProfile, resolve_model_profile, resolve_profile_api_key, validate_base_url


class BackgroundUnavailable(RuntimeError):
    """Defer low-priority work without switching models or providers."""


def _read_metrics(data: bytes) -> bool:
    required = {"llamacpp:requests_processing", "llamacpp:requests_deferred"}
    for line in data.decode("utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in required:
            value = float(parts[1])
            if not math.isfinite(value) or value < 0:
                raise ValueError("invalid load")
            if value:
                return False
            required.remove(parts[0])
    if required:
        raise ValueError("incomplete load")
    return True


async def _workstation_idle(profile: ModelProfile, settings: BotSettings) -> bool | None:
    """Return None for an unsupported metrics endpoint. Never query slots or prompts."""
    base = validate_base_url(profile.base_url or settings.openai_base_url)
    if not base or "?" in base or "#" in base:
        raise BackgroundUnavailable("invalid endpoint")
    url = base.removesuffix("/v1") + "/metrics"
    key = resolve_profile_api_key(profile, settings)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    params = {"model": profile.model, "autoload": "false"}
    try:
        async with asyncio.timeout(2), httpx.AsyncClient(follow_redirects=False) as client:
            async with client.stream("GET", url, params=params, headers=headers) as response:
                if response.status_code in (404, 405, 501):
                    return None
                if response.status_code in (429, 503):
                    return False
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes(8192):
                    data.extend(chunk)
                    if len(data) > 128 * 1024:
                        raise ValueError("oversized metrics")
                return _read_metrics(data)
    except (TimeoutError, httpx.HTTPError, ValueError) as exc:
        raise BackgroundUnavailable("metrics unavailable") from exc


class VideoQueue:
    def __init__(self):
        self.idle = asyncio.Event()
        self.idle.set()
        self.inference = asyncio.Lock()
        self.background = asyncio.Lock()
        self.short = asyncio.Lock()
        self.foreground = 0
        self.paused = False
        self.users: set[int] = set()
        self.tasks: set[asyncio.Task] = set()
        self.cache: dict[tuple, tuple[float, str]] = {}

    def set_paused(self, paused: bool) -> None:
        self.paused = paused

    @asynccontextmanager
    async def slot(self, profile: ModelProfile, settings: BotSettings, model: str, *, video=False):
        """Yield one batch. Scheduled work never waits ahead of a user request."""
        from core.llm_client import get_active_model_cooldowns

        while True:
            if self.paused or settings.primary_model != model or model in get_active_model_cooldowns():
                raise BackgroundUnavailable("paused, cooling down or changed model")
            if not video and (self.foreground or self.inference.locked() or self.users):
                raise BackgroundUnavailable("interactive work pending")
            await self.idle.wait()
            async with self.inference:
                if self.foreground:
                    continue
                if self.paused or settings.primary_model != model:
                    raise BackgroundUnavailable("paused or changed model")
                idle = await _workstation_idle(profile, settings) if profile.backend == "openai_compat" else True
                if self.paused or settings.primary_model != model or model in get_active_model_cooldowns():
                    raise BackgroundUnavailable("paused, cooling down or changed model")
                if not self.foreground and (idle or (idle is None and video)):
                    yield idle is None
                    return
            if not video:
                raise BackgroundUnavailable("workstation busy or load unknown")
            await asyncio.sleep(4)

    @contextmanager
    def chatting(self):
        self.foreground += 1
        self.idle.clear()
        try:
            yield
        finally:
            self.foreground -= 1
            if not self.foreground:
                self.idle.set()

    def cached(self, key: tuple) -> str | None:
        now = asyncio.get_running_loop().time()
        self.cache = {k: v for k, v in self.cache.items() if v[0] > now}
        return self.cache.get(key, (0, None))[1]

    def remember(self, key: tuple, text: str):
        if len(self.cache) >= 32:
            self.cache.pop(next(iter(self.cache)))
        self.cache[key] = (asyncio.get_running_loop().time() + 300, text)

    async def close(self):
        pending = list(self.tasks)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self.cache.clear()
        self.users.clear()


def video_queue() -> VideoQueue:
    # Keep synchronization primitives on their owning loop, including isolated test loops.
    loop = asyncio.get_running_loop()
    queue = getattr(loop, "_discord_video_queue", None)
    if queue is None:
        queue = VideoQueue()
        loop._discord_video_queue = queue
    return queue


async def generate_background(*, client, settings: BotSettings, contents, config,
                              context_label: str, timeout: float = 25.0, logger=None):
    """Try one scheduled, tool-free request with the active primary profile."""
    from core.llm_client import generate_with_fallback

    if getattr(config, "tools", None):
        raise ValueError("background generation cannot use tools")
    model = settings.primary_model
    with use_runtime_settings(settings):
        profile = await asyncio.to_thread(resolve_model_profile, model, settings)
        async with video_queue().slot(profile, settings, model), asyncio.timeout(timeout):
            return await generate_with_fallback(
                client=client, models_to_try=[model], settings=settings, contents=contents,
                config=config, timeout=timeout, context_label=context_label, logger=logger,
                background_profile=profile, use_cooldown=False,
            )
