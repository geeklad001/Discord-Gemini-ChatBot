"""Discord attachment and sticker assembly. Re-export the existing media API."""

import asyncio
import html
import logging
import re
import urllib.parse
from dataclasses import replace
from typing import Optional

import discord
from google.genai import types

from core.config import MAX_AUDIO_ATTACHMENT_BYTES, MAX_AUDIO_DURATION_SECONDS, MAX_IMAGE_ATTACHMENT_BYTES
from core.image_status import ImageEvent, ImageTrace, current_image_trace
from core.media_audio import (
    AUDIO_EXT_MIME_MAP,
    SUPPORTED_AUDIO_EXTENSIONS,
    get_audio_mime_type,
    is_audio_attachment,
    load_bounded_audio_attachment,
)
from core.media_images import convert_image_or_gif_for_gemini, convert_image_or_gif_for_gemini_async, prepare_image
from core.media_web import (
    _extract_clean_urls,
    _safe_stream_get,
    fetch_url_preview,
    is_gif_or_media_share_url,
    is_safe_public_url,
    is_safe_public_url_async,
    public_http_client,
)
from engines import video_engine, video_frames, youtube_clip

__all__ = [
    "build_current_message_media_parts", "build_image_attachment_parts", "is_image_attachment",
    "MAX_AUDIO_ATTACHMENT_BYTES", "MAX_AUDIO_DURATION_SECONDS", "MAX_IMAGE_ATTACHMENT_BYTES",
    "AUDIO_EXT_MIME_MAP", "SUPPORTED_AUDIO_EXTENSIONS", "get_audio_mime_type",
    "is_audio_attachment", "load_bounded_audio_attachment", "convert_image_or_gif_for_gemini",
    "convert_image_or_gif_for_gemini_async", "fetch_url_preview", "is_gif_or_media_share_url",
    "is_safe_public_url", "is_safe_public_url_async", "fetch_custom_emojis_stickers_and_gifs",
]


def _sanitize_media_metadata(value: Optional[str], max_len: int = 120) -> str:
    """Strip control characters and angle brackets from untrusted external media metadata."""
    cleaned = re.sub(r"[\x00-\x1f\x7f<>]+", " ", str(value or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned or "未知"


def _wrap_untrusted_media_metadata(value: Optional[str], max_len: int = 120) -> str:
    return f"<untrusted_media_metadata>{_sanitize_media_metadata(value, max_len=max_len)}</untrusted_media_metadata>"


def _is_youtube_thumbnail_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")
        return host == "ytimg.com" or host.endswith(".ytimg.com")
    except Exception:
        return False


async def fetch_custom_emojis_stickers_and_gifs(
    message: discord.Message,
    logger: Optional[logging.Logger] = None,
) -> tuple[list[tuple[str, bytes, str]], list[str]]:
    """從 Discord 訊息抓取自定義表情符號、貼圖 (Stickers) 與 Tenor/Giphy/CDN 動圖連結。"""
    visual_items: list[tuple[str, bytes, str]] = []
    text_notes: list[str] = []

    custom_emojis = re.findall(r'<(a?):(\w+):(\d+)>', message.content or "")
    stickers = getattr(message, "stickers", []) or []

    candidate_gif_urls: list[str] = []
    message_has_youtube_link = any(
        video_engine.extract_youtube_video_id(url)
        for url in _extract_clean_urls(message.content or "")
    )
    for emb in (getattr(message, "embeds", []) or []):
        embed_url = getattr(emb, "url", "") or ""
        is_youtube_embed = bool(video_engine.extract_youtube_video_id(embed_url))
        for image_attr in ("image", "thumbnail"):
            media_url = getattr(getattr(emb, image_attr, None), "url", "") or ""
            if not media_url:
                continue
            if _is_youtube_thumbnail_url(media_url) and (is_youtube_embed or (not embed_url and message_has_youtube_link)):
                continue
            if media_url not in candidate_gif_urls:
                candidate_gif_urls.append(media_url)
        if embed_url and is_gif_or_media_share_url(embed_url) and embed_url not in candidate_gif_urls:
            candidate_gif_urls.append(embed_url)

    for u in _extract_clean_urls(message.content or ""):
        if is_gif_or_media_share_url(u) and u not in candidate_gif_urls:
            candidate_gif_urls.append(u)

    if not custom_emojis and not stickers and not candidate_gif_urls:
        return visual_items, text_notes

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    async with public_http_client(timeout=6.0, headers=headers) as client:
        for is_anim, name, eid in custom_emojis[:3]:
            ext = "gif" if is_anim == "a" else "png"
            url = f"https://cdn.discordapp.com/emojis/{eid}.{ext}?size=96&quality=lossless"
            try:
                res = await _safe_stream_get(
                    client,
                    url,
                    max_bytes=MAX_IMAGE_ATTACHMENT_BYTES,
                    abort_if_exceeds=True,
                    logger=logger,
                )
                if res and res[0] == 200 and res[3]:
                    conv_bytes, conv_mime, anim_flag = await convert_image_or_gif_for_gemini_async(
                        res[3], mime_type=f"image/{ext}", filename=f"{name}.{ext}", logger=logger
                    )
                    if conv_bytes:
                        tag = "動態表情" if anim_flag else "自定義表情"
                        visual_items.append((f"{tag} :{name}:", conv_bytes, conv_mime))
                        if logger:
                            logger.info(f"🎨 成功加載{tag}圖片: :{name}: ({len(conv_bytes)} bytes)")
            except Exception as e:
                if logger:
                    logger.debug(f"下載表情符號 :{name}: 略過: {e}")

        for st in stickers[:2]:
            st_name = _sanitize_media_metadata(getattr(st, "name", "貼圖"))
            st_fmt = str(getattr(st, "format", "")).lower()
            if "lottie" in st_fmt or str(getattr(st, "url", "")).lower().endswith(".json"):
                text_notes.append(f"(系統提示：使用者傳送了 Discord 動態貼圖【{st_name}】，請根據貼圖名稱與氣氛自然回應)")
                if logger:
                    logger.info(f"🎨 偵測到 Lottie 向量貼圖: {st_name} (已注入文字描述)")
                continue
            try:
                res = await _safe_stream_get(
                    client,
                    st.url,
                    max_bytes=MAX_IMAGE_ATTACHMENT_BYTES,
                    abort_if_exceeds=True,
                    logger=logger,
                )
                if res and res[0] == 200 and res[3]:
                    _, _, st_headers, st_bytes = res
                    st_ctype = st_headers.get("content-type") or st_headers.get("Content-Type") or ""
                    conv_bytes, conv_mime, anim_flag = await convert_image_or_gif_for_gemini_async(
                        st_bytes,
                        mime_type=st_ctype,
                        filename=st.url.split("?")[0],
                        logger=logger,
                    )
                    if conv_bytes:
                        tag = "Discord 動態貼圖（依時間排列的標註影格格）" if anim_flag else "Discord 貼圖"
                        visual_items.append((f"{tag}【{st_name}】", conv_bytes, conv_mime))
                        if logger:
                            logger.info(f"🎨 成功加載貼圖圖片: {st_name} ({len(conv_bytes)} bytes, animated={anim_flag})")
                    else:
                        text_notes.append(f"(系統提示：使用者傳送了 Discord 貼圖【{st_name}】，請自然回應)")
            except Exception as e:
                if logger:
                    logger.debug(f"下載貼圖 {st_name} 略過: {e}")
                text_notes.append(f"(系統提示：使用者傳送了 Discord 貼圖【{st_name}】，請自然回應)")

        for gif_url in candidate_gif_urls[:1]:
            try:
                res = await _safe_stream_get(
                    client,
                    gif_url,
                    max_bytes=MAX_IMAGE_ATTACHMENT_BYTES,
                    abort_if_exceeds=True,
                    allowed_content_types=("image/", "text/html"),
                    logger=logger,
                )
                if not res:
                    continue
                status_code, final_url, resp_headers, body_bytes = res
                if status_code != 200 or not body_bytes:
                    continue
                ctype = (resp_headers.get("content-type") or resp_headers.get("Content-Type") or "").lower()
                raw_img_bytes = None
                effective_url = final_url or gif_url

                if "text/html" in ctype:
                    html_str = body_bytes[:120000].decode("utf-8", errors="ignore")
                    og_match = re.search(
                        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\'](https?://[^"\']+\.gif[^"\']*)["\']',
                        html_str,
                        re.IGNORECASE,
                    ) or re.search(
                        r'<meta[^>]+content=["\'](https?://[^"\']+\.gif[^"\']*)["\'][^>]+property=["\']og:image["\']',
                        html_str,
                        re.IGNORECASE,
                    )
                    if og_match:
                        real_gif_url = html.unescape(og_match.group(1))
                        img_res = await _safe_stream_get(
                            client,
                            real_gif_url,
                            max_bytes=MAX_IMAGE_ATTACHMENT_BYTES,
                            abort_if_exceeds=True,
                            logger=logger,
                        )
                        if img_res and img_res[0] == 200 and img_res[3]:
                            _, img_final_url, img_headers, raw_img_bytes = img_res
                            ctype = (img_headers.get("content-type") or img_headers.get("Content-Type") or "image/gif").lower()
                            effective_url = img_final_url or real_gif_url
                elif ctype.startswith("image/") or effective_url.lower().split("?")[0].endswith((".gif", ".webp", ".png", ".jpg", ".jpeg")):
                    raw_img_bytes = body_bytes

                if raw_img_bytes and len(raw_img_bytes) <= MAX_IMAGE_ATTACHMENT_BYTES:
                    conv_bytes, conv_mime, anim_flag = await convert_image_or_gif_for_gemini_async(
                        raw_img_bytes, mime_type=ctype, filename=effective_url.split("?")[0], logger=logger
                    )
                    if conv_bytes:
                        label_str = "動圖（含時間標籤的依序影格格）" if anim_flag else "分享圖片"
                        visual_items.append((label_str, conv_bytes, conv_mime))
                        if logger:
                            logger.info(f"🎞️ 成功加載並轉換外部 GIF/圖片連結: {gif_url} ({len(conv_bytes)} bytes, animated={anim_flag})")
            except Exception as e:
                if logger:
                    logger.debug(f"外部 GIF 連結 {gif_url} 加載略過: {e}")

    return visual_items, text_notes


def is_image_attachment(att: discord.Attachment) -> bool:
    name = (getattr(att, "filename", "") or "").lower()
    mime = (getattr(att, "content_type", "") or "").lower()
    return mime.startswith("image/") or name.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".apng"))


async def build_image_attachment_parts(
    msg: discord.Message,
    logger: Optional[logging.Logger] = None,
) -> list[types.Part]:
    """Load images from a current message or an already authorized reference. Never follow links."""
    parts = []
    trace = current_image_trace.get() or ImageTrace()
    guild = getattr(getattr(msg, "guild", None), "id", 0)
    channel = getattr(getattr(msg, "channel", None), "id", None)
    author = getattr(getattr(msg, "author", None), "id", None)
    scope = (guild, channel, author) if channel and author else None
    total_bytes = total_views = 0
    for att in getattr(msg, "attachments", ()) or ():
        if not is_image_attachment(att):
            continue
        rejected = ImageEvent(width=getattr(att, "width", 0) or 0, height=getattr(att, "height", 0) or 0)
        size = getattr(att, "size", None)
        if not isinstance(size, int) or size <= 0 or size > MAX_IMAGE_ATTACHMENT_BYTES:
            trace.events.append(replace(rejected, reason="單張圖片須在 10 MiB 以內"))
            continue
        if total_views >= 10 or total_bytes >= MAX_IMAGE_ATTACHMENT_BYTES:
            trace.events.append(replace(rejected, reason="本則圖片超過處理預算"))
            break
        try:
            raw = await asyncio.wait_for(att.read(), timeout=15)
        except Exception as exc:
            trace.events.append(replace(rejected, reason="圖片下載失敗"))
            if logger:
                logger.warning("圖片下載失敗 (%s)", type(exc).__name__)
            continue
        image = await asyncio.to_thread(prepare_image, raw, scope)
        if total_bytes + image.size > MAX_IMAGE_ATTACHMENT_BYTES or total_views + len(image.views) > 10:
            trace.events.append(replace(image.event, status="failed", reason="本則圖片超過處理預算"))
            break
        trace.events.append(image.event)
        if not image.views:
            if logger:
                logger.warning("圖片未載入 (%s)", image.event.reason)
            continue
        total_views += len(image.views)
        total_bytes += image.size
        if image.event.status == "animated":
            parts.append(types.Part.from_text(text="動圖縮圖依序標示影格序號與時間。"))
        elif image.event.status == "tiled":
            parts.append(types.Part.from_text(
                text="同一張圖片的全圖及左上、右上、左下、右下四張局部放大圖。分區有重疊，請勿重複計算。"
            ))
        parts.extend(types.Part.from_bytes(data=data, mime_type=image.mime) for data in image.views)
    if trace.failed:
        parts.append(types.Part.from_text(text=f"{trace.failure_message} 不得猜測未讀取圖片的內容。"))
    return parts


async def build_current_message_media_parts(
    msg: discord.Message,
    context_label: str = "Chat",
    logger: Optional[logging.Logger] = None,
    *,
    enable_audio: bool = False,
    is_japanese_mode: Optional[bool] = None,
) -> list[types.Part]:
    """為當前觸發的 Discord 訊息建立多模態 Parts（YouTube、短影片、圖片/GIF、語音、表情符號與貼圖）。"""
    media_parts: list[types.Part] = []

    clean_content = msg.clean_content or ""
    clean_lower = clean_content.lower()
    if "http" in clean_lower or "youtu.be" in clean_lower or "youtube.com" in clean_lower:
        yt_items = video_engine.find_all_youtube_urls(clean_content)
        for item in yt_items[:1]:
            info = await video_engine.fetch_youtube_video_info(item["canonical_url"])
            max_dur = video_engine.get_max_youtube_duration_seconds()
            safe_title_tag = _wrap_untrusted_media_metadata(info.get("title"))

            if not info["success"]:
                media_parts.append(types.Part.from_text(
                    text=f"\n[系統提示：使用者分享了 YouTube 影片（{item['canonical_url']}），但無法取得其公開資訊（原因：{info.get('error', '未知原因')}）。請禮貌告知使用者確認影片是否設為公開。]"
                ))
            elif info["is_live"]:
                media_parts.append(types.Part.from_text(
                    text=f"\n[系統提示：使用者分享了 YouTube 即時直播 {safe_title_tag}（{item['canonical_url']}）。目前系統僅支援已結束的短影片或一般錄播影片分析，不支援即時串流直播。請親切告知使用者。]"
                ))
            elif not info["duration_sec"]:
                max_str = video_engine.format_duration(max_dur)
                media_parts.append(types.Part.from_text(
                    text=(
                        f"\n[系統提示：使用者分享了 YouTube 影片 {safe_title_tag}（{item['canonical_url']}），"
                        f"但無法驗證該影片的長度資訊。為保護系統額度與避免載入過長影片，系統未載入該影片畫面。"
                        f"請禮貌告知使用者無法確認影片時長，建議提供 {max_str} 以內的短片、Shorts 或改以文字討論。]"
                    )
                ))
            elif info["duration_sec"] > max_dur:
                dur_str = video_engine.format_duration(info["duration_sec"])
                max_str = video_engine.format_duration(max_dur)
                media_parts.append(types.Part.from_text(
                    text=(
                        f"\n[系統提示：使用者分享了 YouTube 影片 {safe_title_tag}（{item['canonical_url']}），"
                        f"但該影片時長為 **{dur_str}**，已超過短影片分析上限（目前上限為 **{max_str}**）。"
                        f"影片過長，為避免久候暫未載入畫面內容。"
                        f"請親切告知使用者影片時長超過上限，建議提供 {max_str} 以內的精華短片、Shorts 或直接以文字討論。]"
                    )
                ))
            elif info.get("is_unlisted"):
                # Gemini only accepts public YouTube links. Use the same bounded, no-login
                # downloader as local vision and verify the actual clip before sending.
                try:
                    limit = min(video_engine.get_max_video_attachment_bytes(), 12 * 1024 * 1024)
                    data = await youtube_clip.download_clip(item["video_id"], max_bytes=limit)
                    actual = await video_frames.probe_duration(data)
                    if actual > max_dur or abs(actual - info["duration_sec"]) > 3:
                        raise ValueError("duration mismatch")
                    mime = "video/webm" if data.startswith(b"\x1a\x45\xdf\xa3") else "video/mp4"
                    media_parts.append(types.Part.from_bytes(data=data, mime_type=mime))
                    media_parts.append(types.Part.from_text(
                        text=f"以下為影片標題 {safe_title_tag}。請依影片畫面回答，可能沒有音軌，勿臆測聲音。"
                    ))
                    if logger:
                        logger.info("🎬 (%s) 不公開列出的影片已改用內嵌資料 (%d bytes)", context_label, len(data))
                except Exception as exc:
                    if logger:
                        logger.warning("影片內嵌失敗 (%s)", type(exc).__name__)
                    media_parts.append(types.Part.from_text(
                        text="這支不公開列出的影片無法載入。請告知使用者改傳短片或截圖，勿推測內容。"
                    ))
            else:
                dur_str = video_engine.format_duration(info["duration_sec"])
                media_parts.append(types.Part.from_uri(file_uri=info["canonical_url"], mime_type="video/mp4"))
                media_parts.append(types.Part.from_text(
                    text=f"\n(系統提示：已附上 YouTube 影片連結 {safe_title_tag}（時長 {dur_str}）。請直接觀看影片畫面、字幕與聲音內容並回應使用者)"
                ))
                if logger:
                    logger.info(f"🎬 ({context_label}) 已附上 YouTube 影片連結: {info['title']} ({dur_str})")

    if msg.attachments:
        video_loaded = False
        audio_loaded = False
        is_voice_flag = bool(getattr(getattr(msg, "flags", None), "voice", False))
        jp_audio_feedback = True if is_japanese_mode is None else bool(is_japanese_mode)
        media_parts.extend(await build_image_attachment_parts(msg, logger=logger))
        for att in msg.attachments:
            if is_image_attachment(att):
                continue
            safe_fname_tag = _wrap_untrusted_media_metadata(att.filename)
            if video_engine.is_video_attachment(att):
                if video_loaded:
                    if logger:
                        logger.debug(f"⚠️ ({context_label}) 單則訊息最多載入 1 個短影片附件，已略過額外影片: {att.filename}")
                    continue
                max_v_bytes = video_engine.get_max_video_attachment_bytes()
                if att.size and att.size > max_v_bytes:
                    max_mb = max_v_bytes // (1024 * 1024)
                    cur_mb = round(att.size / (1024 * 1024), 1)
                    if logger:
                        logger.warning(f"⚠️ 影片附件 {att.filename} 超過大小上限 ({cur_mb}MB > {max_mb}MB)，已略過。")
                    media_parts.append(types.Part.from_text(
                        text=(
                            f"\n[系統提示：使用者上傳了影片附件 {safe_fname_tag} (約 {cur_mb} MB)，"
                            f"超過了本機短影片處理上限（{max_mb} MB）。"
                            f"請禮貌提醒使用者影片過大，建議壓縮或上傳小於 {max_mb} MB 的精華短片。]"
                        )
                    ))
                    continue
                try:
                    v_mime = video_engine.get_video_mime_type(att)
                    v_data = await att.read()
                    if len(v_data) > max_v_bytes:
                        max_mb = max_v_bytes // (1024 * 1024)
                        cur_mb = round(len(v_data) / (1024 * 1024), 1)
                        if logger:
                            logger.warning(f"⚠️ 影片附件 {att.filename} 實際容量超過上限 ({cur_mb}MB > {max_mb}MB)，已略過。")
                        media_parts.append(types.Part.from_text(
                            text=(
                                f"\n[系統提示：使用者上傳了影片附件 {safe_fname_tag} (約 {cur_mb} MB)，"
                                f"超過了本機短影片處理上限（{max_mb} MB）。"
                                f"請禮貌提醒使用者影片過大，建議壓縮或上傳小於 {max_mb} MB 的精華短片。]"
                            )
                        ))
                        continue
                    media_parts.append(types.Part.from_bytes(data=v_data, mime_type=v_mime))
                    media_parts.append(types.Part.from_text(
                        text=f"\n(系統提示：使用者上傳了短影片檔案 {safe_fname_tag}，請直接觀看畫面、聽取音訊並給出適切回應)"
                    ))
                    video_loaded = True
                    if logger:
                        logger.info(f"🎬 ({context_label}) 成功加載短影片附件: {att.filename} ({len(v_data)} bytes, mime={v_mime})")
                except Exception as vid_err:
                    if logger:
                        logger.error(f"❌ 加載影片附件失敗: {vid_err}")

            elif enable_audio and is_audio_attachment(att, is_voice_message=is_voice_flag):
                if audio_loaded:
                    if logger:
                        logger.debug(f"⚠️ ({context_label}) 單則訊息最多載入 1 個語音/音檔附件，已略過額外音檔: {att.filename}")
                    continue
                audio_bytes, audio_mime, reject_reason = await load_bounded_audio_attachment(att, logger=logger)
                if reject_reason:
                    media_parts.append(types.Part.from_text(
                        text=f"\n[系統提示：使用者傳送了語音/音檔 {safe_fname_tag}，但因超過上限未載入：{reject_reason}。請親切請對方錄短一點重試。]"
                    ))
                    continue
                media_parts.append(types.Part.from_bytes(data=audio_bytes, mime_type=audio_mime))
                if jp_audio_feedback:
                    audio_prompt_text = (
                        f"\n(系統提示：使用者傳送了語音/音檔 {safe_fname_tag}。請直接仔細聆聽對方說的日文或雙語內容：\n"
                        f"1. 在 `[JP]` 區段先以自然日語直接接話回應對方說的內容。\n"
                        f"2. 在 `[ZH]` 區段除了翻譯回覆外，請附上一小段精簡實用的 `🎙️ 口說回饋`："
                        f"先轉寫你聽到的那句日文，再針對發音清晰度、高低音調、長短音/促音或語速自然度給予溫柔具體的鼓勵與建議。)"
                    )
                else:
                    audio_prompt_text = (
                        f"\n(系統提示：使用者傳送了一段語音訊息／音訊附件 {safe_fname_tag}。"
                        f"請直接聆聽裡面的說話內容、語氣與問題，以自然口吻直接回應，無須強制進行外語發音評分。)"
                    )
                media_parts.append(types.Part.from_text(text=audio_prompt_text))
                audio_loaded = True
                if logger:
                    logger.info(
                        f"🎙️ ({context_label}) 成功加載語音/音檔附件: {att.filename} "
                        f"({len(audio_bytes)} bytes, mime={audio_mime})"
                    )

    visual_items, text_notes = await fetch_custom_emojis_stickers_and_gifs(msg, logger=logger)
    for note in text_notes:
        media_parts.append(types.Part.from_text(text=note))
    for label, img_data, img_mime in visual_items:
        media_parts.append(types.Part.from_text(text=f"({label} 的畫面內容如下)："))
        media_parts.append(types.Part.from_bytes(data=img_data, mime_type=img_mime))

    return media_parts
