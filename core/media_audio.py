"""Classification, MIME normalization and bounded reading for Discord audio."""

import logging
import math
from typing import Optional

from core.config import MAX_AUDIO_ATTACHMENT_BYTES, MAX_AUDIO_DURATION_SECONDS

SUPPORTED_AUDIO_EXTENSIONS = (".ogg", ".opus", ".m4a", ".mp3", ".wav", ".webm", ".aac", ".flac")
AUDIO_EXT_MIME_MAP = {
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".webm": "audio/webm",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
}


def is_audio_attachment(att, *, is_voice_message: bool = False) -> bool:
    """判斷 Discord 訊息附件是否為支援的語音或音訊檔案（排除 video/* 與 image/*，並支援原生語音訊息標記）。"""
    if att is None:
        return False
    ctype_l = (getattr(att, "content_type", "") or "").lower().strip()
    fname_l = (getattr(att, "filename", "") or "").lower().strip()
    if ctype_l.startswith(("video/", "image/")):
        return False
    if ctype_l.startswith("audio/"):
        return True
    if fname_l == "voice-message.ogg" or fname_l.endswith(SUPPORTED_AUDIO_EXTENSIONS):
        return True
    if is_voice_message and (not ctype_l or ctype_l == "application/octet-stream"):
        return True
    return False


def get_audio_mime_type(att) -> str:
    """取得語音/音訊附件合適的 MIME Type（移除 codecs 參數並依副檔名映射）。"""
    raw_ctype = (getattr(att, "content_type", "") or "").split(";", 1)[0].strip().lower()
    fname_l = (getattr(att, "filename", "") or "").lower().strip()
    if raw_ctype in ("audio/x-m4a", "audio/m4a"):
        return "audio/mp4"
    if raw_ctype in ("audio/x-wav", "audio/wave"):
        return "audio/wav"
    if raw_ctype == "audio/opus":
        return "audio/ogg"
    if raw_ctype == "audio/mp3":
        return "audio/mpeg"
    if raw_ctype.startswith("audio/"):
        return raw_ctype
    for ext, mime in AUDIO_EXT_MIME_MAP.items():
        if fname_l.endswith(ext):
            return mime
    return "audio/ogg"


def _format_audio_size_limit_msg(max_bytes: int) -> str:
    if max_bytes >= 1024 * 1024:
        return f"音檔大小超過 {max_bytes // (1024 * 1024)} MB 上限。"
    return f"音檔大小超過 {max_bytes} bytes 上限。"


async def load_bounded_audio_attachment(
    att,
    *,
    max_bytes: int = MAX_AUDIO_ATTACHMENT_BYTES,
    max_duration_sec: int = MAX_AUDIO_DURATION_SECONDS,
    logger: Optional[logging.Logger] = None,
) -> tuple[Optional[bytes], Optional[str], Optional[str]]:
    """安全載入語音/音訊附件（讀取前檢查時長與大小上限，讀取後二次驗證大小）。"""
    raw_dur = getattr(att, "duration", None)
    if raw_dur is not None:
        try:
            dur = float(raw_dur)
        except (TypeError, ValueError):
            dur = None
        if dur is not None and math.isfinite(dur) and dur > max_duration_sec:
            return (
                None,
                None,
                f"語音長度為 {dur:.1f} 秒，超過單次上限（{max_duration_sec} 秒），請分段傳送較短的語音。",
            )

    declared_size = getattr(att, "size", None)
    if declared_size and declared_size > max_bytes:
        return None, None, _format_audio_size_limit_msg(max_bytes)

    try:
        data = await att.read()
    except Exception as exc:
        if logger:
            logger.warning(f"⚠️ 讀取音檔附件 {getattr(att, 'filename', 'unknown')} 失敗: {exc}")
        return None, None, "讀取語音檔案失敗，請稍後再試。"

    if not data:
        return None, None, "音檔內容為空。"
    if len(data) > max_bytes:
        return None, None, _format_audio_size_limit_msg(max_bytes)

    return bytes(data), get_audio_mime_type(att), None
