"""Bounded Pillow conversion and animated image sampling."""

import asyncio
import io
import logging
import math
from typing import Optional

from PIL import Image, ImageDraw

_MAX_ANIMATED_FRAMES = 500
_MAX_ANIMATED_SAMPLES = 24
_MAX_ANIMATED_TOTAL_PIXELS = 250_000_000
_ANIM_TILE_WIDTH = 256
_ANIM_TILE_HEIGHT = 220


def convert_image_or_gif_for_gemini(
    raw_bytes: bytes,
    mime_type: str = "",
    filename: str = "",
    logger: Optional[logging.Logger] = None,
) -> tuple[Optional[bytes], str, bool]:
    """
    將圖片、GIF 動圖或 Discord 貼圖（PNG / APNG / GIF）統一轉換為 Gemini Vision 支援的格式：
    - 若為動態 GIF / APNG (n_frames > 1)：依播放時間均勻抽取最多 24 格，保留開頭與結尾，並以時間標籤排列成縮圖格。
    - 若為 Lottie JSON 向量貼圖（非點陣圖）：回傳 (None, "", False)，避免傳送 JSON 造成 API 400 錯誤。
    """
    if not raw_bytes:
        return None, "", False

    stripped = raw_bytes[:32].lstrip()
    if stripped.startswith((b"{", b"[", b"<")):
        return None, "", False

    mime_l = (mime_type or "").lower().strip()
    fname_l = (filename or "").lower().strip()

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            if (
                img.width <= 0
                or img.height <= 0
                or (img.width * img.height) > 25_000_000
                or max(img.width, img.height) > 8192
            ):
                if logger:
                    logger.warning(
                        f"⚠️ 圖片尺寸過大 ({img.width}x{img.height})，已略過以防止記憶體溢位 ({filename or mime_type})"
                    )
                return None, "", False

            n_frames = getattr(img, "n_frames", 1)
            is_anim = bool(getattr(img, "is_animated", False) and n_frames > 1)
            fmt = (img.format or "").upper()

            if is_anim:
                if (
                    n_frames > _MAX_ANIMATED_FRAMES
                    or n_frames * img.width * img.height > _MAX_ANIMATED_TOTAL_PIXELS
                ):
                    if logger:
                        logger.warning(
                            "⚠️ 動圖超過解碼上限，已略過 (%s frames, %s pixels/frame): %s",
                            n_frames,
                            img.width * img.height,
                            filename or mime_type,
                        )
                    return None, "", False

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
                return out_buf.getvalue(), "image/png", True

            # 靜態單格圖片：若原本是 GIF / APNG 或未知格式，統一轉為 PNG
            if fmt == "GIF" or mime_l == "image/gif" or fname_l.endswith(".gif") or mime_l not in ("image/png", "image/jpeg", "image/webp"):
                rgba = img.convert("RGBA")
                out_buf = io.BytesIO()
                rgba.save(out_buf, format="PNG")
                return out_buf.getvalue(), "image/png", False

            return raw_bytes, mime_l, False
    except Image.DecompressionBombError as e:
        if logger:
            logger.warning(f"⚠️ 偵測到 PIL 解壓縮炸彈圖片 ({filename or mime_type}): {e}")
        return None, "", False
    except Exception as e:
        if logger:
            logger.debug(f"圖片/GIF 轉換略過 ({filename or mime_type}): {e}")
        if mime_l in ("image/png", "image/jpeg", "image/webp"):
            return raw_bytes, mime_l, False
        return None, "", False


async def convert_image_or_gif_for_gemini_async(
    raw_bytes: bytes,
    mime_type: str = "",
    filename: str = "",
    logger: Optional[logging.Logger] = None,
) -> tuple[Optional[bytes], str, bool]:
    """Run PIL conversion off the asyncio event loop."""
    return await asyncio.to_thread(convert_image_or_gif_for_gemini, raw_bytes, mime_type, filename, logger)
