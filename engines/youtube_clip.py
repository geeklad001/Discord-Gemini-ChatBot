"""Small, bounded public YouTube video downloads for local video models."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import urllib.parse
from typing import Any

import httpx

_VIDEO_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}\Z")
_MAX_DOWNLOAD_SECONDS = 30
_MAX_REDIRECTS = 4


_GOOGLEVIDEO_LOG_URL = re.compile(r"""https://[^\s"'<>]*googlevideo\.com[^\s"'<>]*""", re.IGNORECASE)


def _redact_googlevideo_log_value(value: Any) -> Any:
    if isinstance(value, tuple):
        return tuple(_redact_googlevideo_log_value(item) for item in value)
    if isinstance(value, list):
        return [_redact_googlevideo_log_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_googlevideo_log_value(item) for key, item in value.items()}
    if isinstance(value, str) or isinstance(value, httpx.URL):
        text = str(value)

        def redact(match: re.Match[str]) -> str:
            try:
                parsed = urllib.parse.urlsplit(match.group(0))
                if parsed.hostname and (parsed.hostname == "googlevideo.com" or parsed.hostname.endswith(".googlevideo.com")):
                    return f"{parsed.scheme}://{parsed.netloc}/<redacted>"
            except ValueError:
                pass
            return match.group(0)

        return _GOOGLEVIDEO_LOG_URL.sub(redact, text)
    return value


class _GooglevideoLogRedactor(logging.Filter):
    """Redact signed video URLs while preserving other httpx log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _redact_googlevideo_log_value(record.msg)
        record.args = _redact_googlevideo_log_value(record.args)
        return True


class _QuietYtDlpLogger:
    """yt-dlp logger that never emits URLs or extractor diagnostics."""

    def debug(self, _message: str) -> None:
        pass

    def info(self, _message: str) -> None:
        pass

    def warning(self, _message: str) -> None:
        pass

    def error(self, _message: str) -> None:
        pass


logging.getLogger("httpx").addFilter(_GooglevideoLogRedactor())


def _googlevideo_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        return parsed.scheme == "https" and parsed.port in (None, 443) and not parsed.username and not parsed.password and (
            host == "googlevideo.com" or host.endswith(".googlevideo.com")
        )
    except (ValueError, TypeError):
        return False


def _public_googlevideo_host(url: str) -> bool:
    if not _googlevideo_url(url):
        return False
    host = urllib.parse.urlsplit(url).hostname or ""
    try:
        results = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        if not results:
            return False
        for result in results:
            address = ipaddress.ip_address(result[4][0])
            if not address.is_global:
                return False
        return True
    except (OSError, ValueError):
        return False


def _extract_progressive_format(video_id: str, max_bytes: int) -> dict[str, Any]:
    """Run yt-dlp's fixed-ID extractor off-loop and return a small HTTPS video stream."""
    try:
        from yt_dlp import YoutubeDL
    except ImportError as exc:  # pragma: no cover - dependency is declared in requirements
        raise RuntimeError("yt-dlp is required for local YouTube video downloads") from exc

    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": 8,
        "retries": 0,
        "extractor_retries": 0,
        "cachedir": False,
        "logger": _QuietYtDlpLogger(),
        "extractor_args": {"youtube": {"skip": ["hls", "dash", "translated_subs"]}},
    }
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    formats = info.get("formats", []) if isinstance(info, dict) else []
    candidates = []
    for item in formats:
        if not isinstance(item, dict):
            continue
        if item.get("vcodec") in (None, "none"):
            continue
        if item.get("protocol") != "https" or not _googlevideo_url(str(item.get("url", ""))):
            continue
        height = int(item.get("height") or 0)
        size = item.get("filesize") or item.get("filesize_approx")
        if height <= 0 or height > 480 or (size is not None and int(size) > max_bytes):
            continue
        candidates.append(item)
    if not candidates:
        raise ValueError("No HTTPS video format fits the configured resolution and byte limits")
    return max(candidates, key=lambda item: (int(item.get("height") or 0), int(item.get("tbr") or 0)))


async def _download_url(url: str, max_bytes: int) -> bytes:
    # Small sequential ranges keep one network transfer active and let us reject a
    # large resource on the first Content-Range, even without size metadata.
    chunk_size = 1024 * 1024
    body = bytearray()
    redirects = 0
    expected = None
    headers = {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"}
    timeout = httpx.Timeout(connect=5, read=8, write=5, pool=5)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers=headers) as client:
        while len(body) < max_bytes:
            if not await asyncio.to_thread(_public_googlevideo_host, url):
                raise ValueError("Invalid video host")
            start = len(body)
            end = min(start + chunk_size, expected or max_bytes) - 1
            async with client.stream("GET", url, headers={"Range": f"bytes={start}-{end}"}) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location or redirects >= _MAX_REDIRECTS:
                        raise ValueError("Invalid video redirect")
                    redirects += 1
                    url = urllib.parse.urljoin(url, location)
                    continue
                response.raise_for_status()
                if response.status_code == 206:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", ""))
                    if not match:
                        raise ValueError("Missing video range")
                    first, last, total = map(int, match.groups())
                    if (first != start or last != min(end, total - 1) or not start < total <= max_bytes
                            or expected not in (None, total)):
                        raise ValueError("Unexpected video range or size")
                    expected = total
                    limit = last + 1
                elif response.status_code == 200 and not start:
                    limit = int(response.headers.get("content-length", max_bytes))
                    if not 0 < limit <= max_bytes:
                        raise ValueError("Video exceeds size limit")
                else:
                    raise ValueError("Unexpected response to range request")
                async for chunk in response.aiter_raw(64 * 1024):
                    if len(body) + len(chunk) > limit:
                        raise ValueError("Oversized response")
                    body.extend(chunk)
                if not body or (expected and len(body) != limit):
                    raise ValueError("Incomplete response")
                if expected is None or len(body) == expected:
                    return bytes(body)
    raise ValueError("Incomplete video")


async def download_clip(video_id: str, *, max_bytes: int) -> bytes:
    """Download a public clip for a canonical 11-character YouTube ID.

    Extraction and transfer are bounded by a 30-second overall deadline. Only a
    yt-dlp-selected HTTPS video format at up to 480p is fetched. Video-only
    formats are accepted because local clip analysis needs no audio.
    """
    if not isinstance(video_id, str) or not _VIDEO_ID_RE.fullmatch(video_id):
        raise ValueError("video_id must be a canonical 11-character YouTube ID")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    async def _work() -> bytes:
        selected = await asyncio.to_thread(_extract_progressive_format, video_id, max_bytes)
        return await _download_url(str(selected["url"]), max_bytes)

    return await asyncio.wait_for(_work(), timeout=_MAX_DOWNLOAD_SECONDS)
