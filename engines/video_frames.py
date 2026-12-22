"""Bounded FFmpeg sampling and timestamped contact sheets."""

import asyncio
import io
import json
import math
import re
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageStat

_MAX_BYTES = 50 * 1024 * 1024
_MAX_DURATION = 3600
_MAX_FRAMES = 36
_SIZE = (384, 216)
_FRAME_BYTES = math.prod(_SIZE) * 3
_GLOBAL_OPTIONS = ["-hide_banner", "-max_alloc", str(64 * 1024 * 1024)]
_TIMESTAMP = re.compile(rb"\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:\s*([^\s]+)")


def _input_options(data: bytes) -> list[str]:
    if not data or len(data) > _MAX_BYTES:
        raise ValueError("影片資料為空或超過 50 MB。")
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return ["-f", "matroska"]
    if data[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip"):
        # The seekable temp file supports MP4/MOV with metadata at EOF.
        return ["-f", "mov", "-enable_drefs", "0", "-use_absolute_path", "0"]
    raise ValueError("無法辨識為 MP4、MOV、WebM 或 MKV 影片。")


async def _read_limited(stream: asyncio.StreamReader, limit: int) -> bytes:
    result = bytearray()
    while chunk := await stream.read(65536):
        result.extend(chunk)
        if len(result) > limit:
            raise ValueError("影片工具輸出超過安全限制。")
    return bytes(result)


async def _run(tool: str, args: list[str], timeout: float, limit: int) -> tuple[bytes, bytes]:
    try:
        proc = await asyncio.create_subprocess_exec(
            tool, *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"主機缺少 {tool}，無法進行影片影格取樣。") from exc
    readers = (
        asyncio.create_task(_read_limited(proc.stdout, limit)),
        asyncio.create_task(_read_limited(proc.stderr, 256 * 1024)),
    )
    try:
        stdout, stderr, exit_code = await asyncio.wait_for(
            asyncio.gather(*readers, proc.wait()), timeout,
        )
        if exit_code != 0:
            raise ValueError("無法解析此影片，請確認檔案格式及內容。")
        return stdout, stderr
    except TimeoutError as exc:
        raise ValueError("影片處理逾時。") from exc
    finally:
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            # Drain closed process pipes too, including on Windows.
            await proc.communicate()


def _input_args(options: list[str], path: Path) -> list[str]:
    return [
        "-protocol_whitelist", "file,pipe", "-probesize", "4194304",
        "-analyzeduration", "5000000", *options, "-i", str(path),
    ]


async def _probe(options: list[str], path: Path) -> float:
    stdout, _ = await _run("ffprobe", [
        *_GLOBAL_OPTIONS, "-v", "error", *_input_args(options, path), "-select_streams", "V:0",
        "-show_entries", "format=duration:stream=duration,width,height",
        "-of", "json",
    ], 8, 16384)
    try:
        metadata = json.loads(stdout)
        stream = metadata["streams"][0]
        width, height = stream["width"], stream["height"]
        duration = stream.get("duration")
        if duration in (None, "N/A"):
            duration = metadata["format"]["duration"]
        duration = float(duration)
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("無法確認影片長度或尺寸。") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("無法確認影片長度。")
    if not (0 < width <= 8192 and 0 < height <= 8192 and width * height <= 4096 * 2160):
        raise ValueError("影片解析度超過取樣限制。")
    return duration


async def probe_duration(data: bytes) -> float:
    """Read the playable video duration from a supported local container."""
    options = _input_options(data)
    with tempfile.TemporaryDirectory(prefix="discord-video-") as directory:
        path = Path(directory) / "input"
        await asyncio.to_thread(path.write_bytes, data)
        return await _probe(options, path)


async def sample_video(
    data: bytes, *, max_frames: int, start: float = 0.0, end: float | None = None,
) -> list[tuple[float, bytes]]:
    """Return ordered pairs of source time in seconds and RGB JPEG bytes."""
    options = _input_options(data)
    if not 1 <= max_frames <= _MAX_FRAMES:
        raise ValueError(f"取樣張數必須介於 1 到 {_MAX_FRAMES}。")
    if not math.isfinite(start) or start < 0 or (end is not None and not math.isfinite(end)):
        raise ValueError("影格取樣時間無效。")
    with tempfile.TemporaryDirectory(prefix="discord-video-") as directory:
        path = Path(directory) / "input"
        await asyncio.to_thread(path.write_bytes, data)
        duration = await _probe(options, path)
        end = duration if end is None else min(duration, end)
        if not start < end <= _MAX_DURATION:
            raise ValueError("影格取樣範圍無效或超過 60 分鐘。")
        span = end - start
        candidates = min(max_frames * 3, max(max_frames, math.ceil(span * 4)))
        rate = candidates / max(span, 0.001)
        width, height = _SIZE
        vf = (
            f"trim=duration={span:.9f},"
            f"select='isnan(prev_selected_t)+gt(floor(t*{rate:.9f}),"
            f"floor(prev_selected_t*{rate:.9f}))',"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=rgb24,showinfo"
        )
        raw, log = await _run("ffmpeg", [
            *_GLOBAL_OPTIONS, "-nostdin", "-loglevel", "info", "-filter_threads", "1", "-threads", "1",
            "-max_pixels", str(4096 * 2160), "-ss", f"{start:.9f}",
            *_input_args(options, path), "-map", "0:V:0", "-an", "-sn", "-dn",
            "-t", f"{span:.9f}", "-vf", vf, "-fps_mode", "passthrough",
            "-frames:v", str(candidates), "-threads", "1", "-f", "rawvideo", "pipe:1",
        ], 30, candidates * _FRAME_BYTES)
    count = len(raw) // _FRAME_BYTES
    timestamps = [start + float(value) for value in _TIMESTAMP.findall(log)]
    if not count or len(raw) % _FRAME_BYTES or len(timestamps) < count:
        raise ValueError("未能從指定範圍擷取影格。")
    return await asyncio.to_thread(_choose_frames, raw, timestamps[:count], max_frames, start, end)


def _to_jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=86)
    return out.getvalue()


def _difference(left: Image.Image, right: Image.Image) -> float:
    return sum(ImageStat.Stat(ImageChops.difference(left, right)).mean) / 3


def _choose_frames(
    raw: bytes, timestamps: list[float], limit: int, start: float, end: float,
) -> list[tuple[float, bytes]]:
    buckets = [[] for _ in range(limit)]
    previous = None
    for index, timestamp in enumerate(timestamps):
        if not start <= timestamp < end:
            continue
        offset = index * _FRAME_BYTES
        image = Image.frombytes("RGB", _SIZE, raw[offset:offset + _FRAME_BYTES])
        signature = image.resize((40, 23))
        motion = _difference(signature, previous) if previous is not None else 0
        previous = signature
        bucket = min(limit - 1, int((timestamp - start) * limit / (end - start)))
        buckets[bucket].append((motion, timestamp, image, signature))
    selected = []
    signatures = []
    for bucket in buckets:
        for _, timestamp, image, signature in sorted(bucket, key=lambda item: -item[0]):
            if all(_difference(signature, earlier) >= 3 for earlier in signatures):
                selected.append((timestamp, _to_jpeg(image)))
                signatures.append(signature)
                break
    if not selected:
        raise ValueError("未能從指定範圍擷取影格。")
    return selected


def make_sheets(frames: list[tuple[float, bytes]], *, per_sheet: int = 6) -> list[bytes]:
    """Return chronological JPEG contact sheets, each at most 1152 × 1152."""
    if not 1 <= per_sheet <= 12:
        raise ValueError("每張聯絡表必須包含 1 至 12 張影格。")
    ordered = sorted(frames, key=lambda frame: frame[0])
    sheets = []
    for start in range(0, len(ordered), per_sheet):
        group = ordered[start:start + per_sheet]
        columns = min(len(group), 3)
        rows = math.ceil(len(group) / columns)
        cell_width, cell_height = _SIZE[0], _SIZE[1] + 24
        sheet = Image.new("RGB", (cell_width * columns, cell_height * rows), "#181818")
        draw = ImageDraw.Draw(sheet)
        for index, (timestamp, jpeg) in enumerate(group):
            x = index % columns * cell_width
            y = index // columns * cell_height
            with Image.open(io.BytesIO(jpeg)) as image:
                image.thumbnail(_SIZE)
                sheet.paste(image, (x + (cell_width - image.width) // 2, y))
            minutes, milliseconds = divmod(round(timestamp * 1000), 60000)
            draw.text((x + 8, y + _SIZE[1] + 5), f"{minutes:02d}:{milliseconds / 1000:06.3f}",
                      fill="white")
        sheets.append(_to_jpeg(sheet))
    return sheets
