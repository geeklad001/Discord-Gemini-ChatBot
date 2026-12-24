"""Bounded Pillow conversion and animated image sampling."""

import asyncio
import hashlib
import io
import logging
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Optional

from PIL import Image, ImageDraw

from core.config import MAX_IMAGE_ATTACHMENT_BYTES
from core.image_status import ImageEvent

_MAX_ANIMATED_FRAMES = 500
_MAX_ANIMATED_SAMPLES = 24
_MAX_ANIMATED_TOTAL_PIXELS = 250_000_000
_ANIM_TILE_WIDTH = 256
_ANIM_TILE_HEIGHT = 220
_MAX_STATIC_PIXELS = 45_000_000
_MAX_STATIC_EDGE = 10_000
_MAX_VIEW_EDGE = 1536
_CACHE_BYTES = 32 * 1024 * 1024
_CACHE_SECONDS = 300
# The worker owns the lock for the full decode even when its caller is cancelled.
_DECODE_LOCK = threading.Lock()


@dataclass(frozen=True)
class PreparedImage:
    event: ImageEvent
    views: tuple[bytes, ...] = ()
    mime: str = ""

    @property
    def size(self) -> int:
        return sum(map(len, self.views))


_cache: OrderedDict[tuple[int, int, int, str], tuple[float, PreparedImage]] = OrderedDict()


def _thumbnail(img: Image.Image, box: tuple[int, int, int, int], edge: int) -> bytes:
    # Resize each source region directly and encode only the smaller view.
    left, top, right, bottom = box
    scale = min(1.0, edge / max(right - left, bottom - top))
    size = (max(1, round((right - left) * scale)), max(1, round((bottom - top) * scale)))
    with img.resize(size, box=box, resample=Image.Resampling.LANCZOS, reducing_gap=2.0) as view:
        out = io.BytesIO()
        if "A" in view.getbands() or "transparency" in view.info:
            # Invisible pixels must not become visible when flattening to JPEG.
            rgba = view.convert("RGBA")
            canvas = Image.new("RGB", view.size, "white")
            canvas.paste(rgba, mask=rgba.getchannel("A"))
        else:
            canvas = view.convert("RGB")
        canvas.save(out, format="JPEG", quality=90)
        return out.getvalue()


def _large_views(img: Image.Image, tiles: bool) -> tuple[bytes, ...]:
    w, h = img.size
    whole = _thumbnail(img, (0, 0, w, h), 1024 if tiles else _MAX_VIEW_EDGE)
    if not tiles:
        return (whole,)
    # Overlap helps read labels at grid boundaries. Retain the overview for layout.
    half_w, half_h = math.ceil(w * 0.55), math.ceil(h * 0.55)
    return (whole, *(
        _thumbnail(img, (x, y, x + half_w, y + half_h), _MAX_VIEW_EDGE)
        for y in (0, h - half_h) for x in (0, w - half_w)
    ))


def prepare_image(raw: bytes, scope: tuple[int, int, int] | None, *, tiles: bool = True) -> PreparedImage:
    """Decode a bounded attachment. Cache only validated output within the source author's channel."""
    if not raw or len(raw) > MAX_IMAGE_ATTACHMENT_BYTES:
        return PreparedImage(ImageEvent(reason="圖片大小不符限制"))
    digest = hashlib.sha256(raw).hexdigest()
    key = (*scope, digest) if scope and tiles else None
    with _DECODE_LOCK:
        now = time.monotonic()
        for expired in [k for k, (until, _) in _cache.items() if until <= now]:
            del _cache[expired]
        if key and key in _cache:
            _cache.move_to_end(key)
            hit = _cache[key][1]
            return replace(hit, event=replace(hit.event, cached=True))
        result = _decode(raw, digest, tiles)
        if result.size > MAX_IMAGE_ATTACHMENT_BYTES:
            return PreparedImage(replace(result.event, status="failed", reason="圖片轉換後過大"))
        if key and result.views:
            while _cache and (len(_cache) >= 32 or sum(v.size for _, v in _cache.values()) + result.size > _CACHE_BYTES):
                _cache.popitem(last=False)
            _cache[key] = (now + _CACHE_SECONDS, result)
        return result


def _decode(raw: bytes, digest: str, tiles: bool) -> PreparedImage:
    width = height = 0

    def error(reason: str) -> PreparedImage:
        return PreparedImage(ImageEvent(width, height, reason=reason, digest=digest))

    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP", "GIF")) as img:
            width, height = img.size
            pixels = width * height
            edge = max(width, height)
            if min(width, height) <= 0 or pixels > _MAX_STATIC_PIXELS or edge > _MAX_STATIC_EDGE:
                return error("圖片超過安全尺寸")
            # GIF frame enumeration may decode deltas. Keep its original size guard before enumeration.
            large = pixels > 25_000_000 or edge > 8192
            if large and (img.format == "GIF" or getattr(img, "is_animated", False)):
                return error("動圖超過安全尺寸")
            if getattr(img, "is_animated", False):
                n_frames = img.n_frames
                if n_frames > _MAX_ANIMATED_FRAMES or n_frames * pixels > _MAX_ANIMATED_TOTAL_PIXELS:
                    return error("動圖過長或總像素過多")
                return PreparedImage(ImageEvent(width, height, "animated", digest=digest),
                                     (_sample_animation(img, n_frames),), "image/png")

            img.load()  # Verify the compressed payload before forwarding to an inference provider.
            if large:
                views = _large_views(img, tiles)
                return PreparedImage(ImageEvent(width, height, "tiled" if tiles else "resized", digest=digest),
                                     views, "image/jpeg")
            if img.format == "GIF":
                out = io.BytesIO()
                img.convert("RGBA").save(out, format="PNG")
                raw = out.getvalue()
            return PreparedImage(ImageEvent(width, height, "loaded", digest=digest),
                                 (raw,), "image/png" if img.format == "GIF" else Image.MIME[img.format])
    except Image.DecompressionBombError:
        return error("圖片超過安全尺寸")
    except Exception:
        return error("檔案損壞或格式不支援")


def _sample_animation(img: Image.Image, n_frames: int) -> bytes:
    durations: list[int] = []
    elapsed_ms = 0
    for idx in range(n_frames):
        img.seek(idx)
        duration_ms = max(20, int(img.info.get("duration", 100) or 100))
        durations.append(duration_ms)
        elapsed_ms += duration_ms

    sample_count = min(n_frames, _MAX_ANIMATED_SAMPLES, max(8, math.ceil(elapsed_ms / 250)))
    target_times = [round(i * (elapsed_ms - 1) / max(1, sample_count - 1)) for i in range(sample_count)]
    frame_indices: list[int] = []
    cursor = 0
    for target in target_times:
        while cursor < n_frames - 1 and sum(durations[:cursor + 1]) <= target:
            cursor += 1
        if not frame_indices or cursor != frame_indices[-1]:
            frame_indices.append(cursor)
    if frame_indices[-1] != n_frames - 1:
        frame_indices.append(n_frames - 1)
    frame_indices = frame_indices[:_MAX_ANIMATED_SAMPLES]
    if frame_indices[-1] != n_frames - 1:
        frame_indices[-1] = n_frames - 1

    columns = 4
    rows = math.ceil(len(frame_indices) / columns)
    gap, label_h = 8, 22
    tile_w, tile_h = _ANIM_TILE_WIDTH, _ANIM_TILE_HEIGHT
    canvas = Image.new("RGB", (columns * tile_w + (columns + 1) * gap, rows * (tile_h + label_h) + (rows + 1) * gap), (30, 31, 34))
    draw = ImageDraw.Draw(canvas)
    frame_starts: list[int] = []
    elapsed = 0
    for duration in durations:
        frame_starts.append(elapsed)
        elapsed += duration
    for pos, idx in enumerate(frame_indices):
        img.seek(idx)
        frame = img.convert("RGBA")
        frame.thumbnail((tile_w, tile_h), Image.Resampling.LANCZOS)
        col, row = pos % columns, pos // columns
        x = gap + col * (tile_w + gap)
        y = gap + row * (tile_h + label_h + gap)
        background = Image.new("RGBA", (tile_w, tile_h), (18, 19, 21, 255))
        background.alpha_composite(frame, ((tile_w - frame.width) // 2, (tile_h - frame.height) // 2))
        canvas.paste(background.convert("RGB"), (x, y))
        timestamp = frame_starts[idx] / 1000
        draw.text((x + 4, y + tile_h + 3), f"Frame {idx + 1}/{n_frames} · {timestamp:.2f}s", fill=(240, 240, 240))
    out_buf = io.BytesIO()
    canvas.save(out_buf, format="PNG", optimize=True)
    return out_buf.getvalue()


def convert_image_or_gif_for_gemini(
    raw_bytes: bytes,
    mime_type: str = "",
    filename: str = "",
    logger: Optional[logging.Logger] = None,
) -> tuple[Optional[bytes], str, bool]:
    """Compatibility API for stickers, external images and single-image callers."""
    result = prepare_image(raw_bytes, None, tiles=False)
    if not result.views:
        if logger:
            logger.warning("圖片未載入 (%s)", result.event.reason)
        return None, "", False
    return result.views[0], result.mime, result.event.status == "animated"


async def convert_image_or_gif_for_gemini_async(
    raw_bytes: bytes,
    mime_type: str = "",
    filename: str = "",
    logger: Optional[logging.Logger] = None,
) -> tuple[Optional[bytes], str, bool]:
    """Run PIL conversion off the asyncio event loop."""
    return await asyncio.to_thread(convert_image_or_gif_for_gemini, raw_bytes, mime_type, filename, logger)
