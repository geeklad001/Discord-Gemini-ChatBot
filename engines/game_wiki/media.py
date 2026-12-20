"""Curated wiki image catalog loading, validation, search, local image resizing, and turn queue."""

from __future__ import annotations

import io
import json
import math
import re
import threading
import urllib.parse
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageOps

from engines.game_wiki.constants import _DELIM_SPLIT_RE, _WHITESPACE_RE, logger
from engines.game_wiki.pack import get_query_synonyms_lower, resolve_wiki_paths

pending_wiki_images: ContextVar[Optional[list[dict]]] = ContextVar(
    "pending_wiki_images",
    default=None,
)

_IMAGE_CATALOG_LOCK = threading.RLock()
_IMAGE_CATALOG_CACHE: dict[str, Any] = {
    "path": "",
    "mtime_ns": None,
    "items": [],
}

_QUERY_PUNCT_RE = re.compile(r"[?？!！。，,、/\\|｜()（）\[\]【】]+")

STORY_CG_MEDIA_KIND = "story_cg"

_STORY_CG_INTENT_RE = re.compile(
    r"(?<![a-z0-9])cg(?![a-z0-9])"
    r"|劇情\s*cg|故事\s*cg|過場|劇情圖|故事圖|名場面|結局圖|結局畫面|劇情畫面|過場圖"
    r"|컷신|cutscene|ending\s*cg|story\s*cg",
    re.IGNORECASE,
)

_STORY_CG_GENERIC_TOKENS = frozenset({
    "cg", "story", "ending", "cutscene", "scene", "劇情", "故事", "過場", "過場圖",
    "劇情圖", "故事圖", "名場面", "結局", "結局圖", "結局畫面", "劇情畫面", "畫面",
    "圖片", "圖", "插圖", "截圖", "防雷", "劇透", "spoiler", "컷신", "劇情cg", "故事cg",
})


def _query_explicitly_requests_story_cg(query: str) -> bool:
    """Return True only when the query explicitly asks for story CG / cutscene imagery."""
    return bool(_STORY_CG_INTENT_RE.search(str(query or "")))


def _parse_positive_int(val: Any) -> Optional[int]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    raw = str(val).strip()
    if raw.isdigit():
        num = int(raw)
        return num if num > 0 else None
    return None


def validate_image_item(item: dict) -> bool:
    """Validate a curated wiki image metadata dict and enforce mandatory source attribution."""
    if not isinstance(item, dict):
        return False

    img_id = str(item.get("id") or "").strip()
    title = str(item.get("title") or "").strip()
    if not img_id or not title:
        return False

    source_type = str(item.get("source_type") or "").strip().lower()
    kind = str(item.get("kind") or "").strip().lower()

    if kind == "png_bytes":
        raw_bytes = item.get("png_bytes")
        filename = str(item.get("filename") or "").strip()
        source_attr = str(item.get("source_label") or "").strip() or str(item.get("source_url") or "").strip()
        return (
            isinstance(raw_bytes, (bytes, bytearray))
            and len(raw_bytes) > 0
            and bool(filename)
            and bool(source_attr)
        )

    if source_type == "discord_message":
        guild_id = _parse_positive_int(item.get("source_guild_id"))
        channel_id = _parse_positive_int(item.get("source_channel_id"))
        message_id = _parse_positive_int(item.get("source_message_id"))
        source_url = str(item.get("source_url") or "").strip()
        parsed = urllib.parse.urlparse(source_url) if source_url else None
        valid_url = bool(
            parsed
            and parsed.scheme.lower() in ("http", "https")
            and parsed.netloc
        )
        source_author = str(item.get("source_author") or "").strip()
        source_channel = (
            str(item.get("source_channel_name") or "").strip()
            or str(item.get("source_label") or "").strip()
        )
        return bool(
            guild_id
            and channel_id
            and message_id
            and valid_url
            and source_author
            and source_channel
        )

    if source_type == "local_file":
        local_path = str(item.get("local_path") or "").strip()
        source_author = str(item.get("source_author") or "").strip()
        source_attr = str(item.get("source_url") or "").strip() or str(item.get("source_label") or "").strip()
        return bool(local_path and source_author and source_attr)

    return False


def _safe_wiki_image_path(rel_path: str) -> Optional[Path]:
    """Resolve `rel_path` safely under the active wiki `pack_root`, blocking path traversal."""
    if not isinstance(rel_path, str):
        return None
    cleaned = rel_path.strip()
    if not cleaned or "\x00" in cleaned:
        return None

    paths = resolve_wiki_paths()
    pack_root = Path(paths["pack_root"]).resolve()
    rel = Path(cleaned)
    if rel.is_absolute():
        return None

    try:
        resolved = (pack_root / rel).resolve()
    except (OSError, ValueError):
        return None

    if not resolved.is_relative_to(pack_root):
        return None
    if not resolved.is_file():
        return None
    return resolved


def prepare_local_image_bytes(path: Path, max_bytes: int = 7_500_000) -> tuple[bytes, str]:
    """Read local image bytes, downscaling non-GIF images proportionally if exceeding `max_bytes`."""
    data = path.read_bytes()
    if len(data) <= max_bytes or path.suffix.lower() == ".gif":
        return (data, path.name)

    with Image.open(io.BytesIO(data)) as img:
        img = ImageOps.exif_transpose(img)
        orig_w, orig_h = img.size
        if orig_w <= 0 or orig_h <= 0:
            return (data, path.name)

        scale = min(0.9, max(0.25, math.sqrt(max_bytes / max(len(data), 1)) * 0.92))
        prefer_png = path.suffix.lower() == ".png"

        # Try proportional PNG downscaling first when source is PNG
        if prefer_png:
            cur_scale = scale
            for _ in range(4):
                nw = max(1, int(orig_w * cur_scale))
                nh = max(1, int(orig_h * cur_scale))
                resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                resized.save(buf, format="PNG", optimize=True)
                out_bytes = buf.getvalue()
                if len(out_bytes) < max_bytes:
                    return (out_bytes, f"{path.stem}.png")
                cur_scale *= 0.72

        # Fallback to flattened RGB JPEG with iterative quality & dimension reduction
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            rgb_img = bg
        else:
            rgb_img = img.convert("RGB")

        cur_scale = min(1.0, scale * 1.15)
        for _ in range(6):
            nw = max(1, int(orig_w * cur_scale))
            nh = max(1, int(orig_h * cur_scale))
            resized = rgb_img if (nw == orig_w and nh == orig_h) else rgb_img.resize((nw, nh), Image.Resampling.LANCZOS)
            for quality in (90, 82, 74, 65):
                buf = io.BytesIO()
                resized.save(buf, format="JPEG", quality=quality, optimize=True)
                out_bytes = buf.getvalue()
                if len(out_bytes) < max_bytes:
                    return (out_bytes, f"{path.stem}.jpg")
            cur_scale *= 0.72

        # Final guaranteed compact JPEG fallback
        tiny = rgb_img.resize((max(1, orig_w // 8), max(1, orig_h // 8)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        tiny.save(buf, format="JPEG", quality=60, optimize=True)
        return (buf.getvalue(), f"{path.stem}.jpg")


def _read_catalog_file_cached(catalog_path: Path) -> list[Any]:
    if not catalog_path.is_file():
        return []
    try:
        mtime_ns = catalog_path.stat().st_mtime_ns
    except OSError:
        return []

    path_str = str(catalog_path)
    with _IMAGE_CATALOG_LOCK:
        if (
            _IMAGE_CATALOG_CACHE["path"] == path_str
            and _IMAGE_CATALOG_CACHE["mtime_ns"] == mtime_ns
            and isinstance(_IMAGE_CATALOG_CACHE["items"], list)
        ):
            return list(_IMAGE_CATALOG_CACHE["items"])

        try:
            raw_data = json.loads(catalog_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            logger.error(f"❌ 解析知識庫圖片目錄失敗 ({catalog_path}): {exc}")
            raw_items: list[Any] = []
        else:
            if isinstance(raw_data, list):
                raw_items = list(raw_data)
            elif isinstance(raw_data, dict) and isinstance(raw_data.get("images"), list):
                raw_items = list(raw_data["images"])
            else:
                logger.warning(f"⚠️ 知識庫圖片目錄格式不符 ({catalog_path})，預期為 list 或 {{'images': [...]}}")
                raw_items = []

        _IMAGE_CATALOG_CACHE["path"] = path_str
        _IMAGE_CATALOG_CACHE["mtime_ns"] = mtime_ns
        _IMAGE_CATALOG_CACHE["items"] = list(raw_items)
        return list(raw_items)


def load_image_catalog() -> list[dict]:
    """Load, merge (with entry-attached images), validate, and deduplicate the curated image catalog."""
    paths = resolve_wiki_paths()
    catalog_path = Path(paths["image_catalog_path"])
    file_items = _read_catalog_file_cached(catalog_path)

    entry_inline_items: list[dict] = []
    entry_img_id_links: dict[str, list[str]] = {}
    try:
        from engines.game_wiki.loader import load_wiki_entries

        entries = load_wiki_entries()
    except Exception as exc:
        logger.debug(f"⚠️ 載入 Wiki 條目附帶圖片設定略過: {exc}")
        entries = []

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("id") or "").strip()
        attached = entry.get("images")
        if not isinstance(attached, list) or not attached:
            continue
        for raw_att in attached:
            if isinstance(raw_att, dict):
                copied = dict(raw_att)
                if eid:
                    eids = [str(x).strip() for x in (copied.get("entry_ids") or []) if str(x).strip()]
                    if eid not in eids:
                        eids.append(eid)
                    copied["entry_ids"] = eids
                entry_inline_items.append(copied)
            elif isinstance(raw_att, str) and eid:
                ref_id = raw_att.strip()
                if ref_id:
                    entry_img_id_links.setdefault(ref_id, []).append(eid)

    validated: list[dict] = []
    seen_ids: set[str] = set()
    for raw_item in [*file_items, *entry_inline_items]:
        if not validate_image_item(raw_item):
            item_id = raw_item.get("id") if isinstance(raw_item, dict) else repr(raw_item)
            logger.warning(f"⚠️ 略過未通過來源歸屬驗證的 Wiki 圖片項目：{item_id}")
            continue

        iid = str(raw_item["id"]).strip()
        if iid in seen_ids:
            continue
        seen_ids.add(iid)

        item_copy = dict(raw_item)
        item_copy["id"] = iid
        eids = [str(x).strip() for x in (item_copy.get("entry_ids") or []) if str(x).strip()]
        for linked_eid in entry_img_id_links.get(iid, []):
            if linked_eid not in eids:
                eids.append(linked_eid)
        item_copy["entry_ids"] = eids
        validated.append(item_copy)

    return validated


def get_wiki_images_for_entry(entry_id: str) -> list[dict]:
    """Return all validated curated images linked to `entry_id` via `entry_ids`, preserving order."""
    target_id = str(entry_id or "").strip()
    if not target_id:
        return []

    matched: list[dict] = []
    seen_ids: set[str] = set()
    for item in load_image_catalog():
        iid = str(item.get("id") or "").strip()
        if not iid or iid in seen_ids:
            continue
        eids = item.get("entry_ids") or []
        if any(str(x).strip() == target_id for x in eids):
            seen_ids.add(iid)
            matched.append(item)
    return matched


def _tokenize_image_query(query: str) -> tuple[str, str, list[str], set[str]]:
    raw = str(query or "").strip().lower()
    cleaned = _QUERY_PUNCT_RE.sub(" ", raw)
    q_norm = _WHITESPACE_RE.sub(" ", cleaned).strip()
    q_compact = q_norm.replace(" ", "")

    tokens: list[str] = []
    seen_tok: set[str] = set()
    for part in [*raw.split(), *_DELIM_SPLIT_RE.split(cleaned)]:
        tok = part.strip()
        if not tok or tok in seen_tok:
            continue
        if len(tok) == 1 and tok.isascii() and not tok.isdigit():
            continue
        seen_tok.add(tok)
        tokens.append(tok)

    syns_map = get_query_synonyms_lower()
    syn_tokens: set[str] = set()
    for probe in [q_norm, q_compact, *tokens]:
        if probe in syns_map:
            syn_tokens.update(s for s in syns_map[probe] if s)
    for syn_k, syn_vals in syns_map.items():
        if syn_k and len(syn_k) >= 2 and (syn_k in q_norm or syn_k in q_compact):
            syn_tokens.update(s for s in syn_vals if s)
    syn_tokens.difference_update(seen_tok)
    return (q_norm, q_compact, tokens, syn_tokens)


def search_wiki_images(
    query: str,
    max_results: int = 2,
    *,
    include_story_cg: bool = False,
) -> list[dict]:
    """Search curated wiki images by title, keywords, entry_ids, source channel, batch, and note.

    Items tagged with `media_kind == "story_cg"` are excluded by default to prevent
    accidental spoiler or wrong-chapter attachments. They are only eligible when
    `include_story_cg=True` or when `query` explicitly requests CG / cutscene imagery,
    and even then must match at least one non-generic subject/chapter/scene token with
    sufficient score (`>= 12.0`).
    """
    if max_results <= 0:
        return []
    q_norm, q_compact, tokens, syn_tokens = _tokenize_image_query(query)
    if not q_norm and not tokens:
        return []

    allow_story_cg = bool(include_story_cg) or _query_explicitly_requests_story_cg(query)
    catalog = load_image_catalog()
    scored: list[tuple[float, int, int, dict]] = []

    for idx, item in enumerate(catalog):
        is_story_cg = str(item.get("media_kind") or "").strip().lower() == STORY_CG_MEDIA_KIND
        if is_story_cg and not allow_story_cg:
            continue

        title_l = str(item.get("title") or "").strip().lower()
        title_c = _WHITESPACE_RE.sub("", title_l)
        keywords_l = [str(k).strip().lower() for k in (item.get("keywords") or []) if str(k).strip()]
        entry_ids_l = [str(e).strip().lower() for e in (item.get("entry_ids") or []) if str(e).strip()]
        series_l = str(item.get("series") or "").strip().lower()
        chapter_l = str(item.get("chapter") or "").strip().lower()
        channel_l = " ".join(
            x for x in (
                str(item.get("source_channel_name") or "").strip().lower(),
                str(item.get("source_label") or "").strip().lower(),
            ) if x
        )
        batch_l = str(item.get("batch") or "").strip().lower()
        note_l = str(item.get("note") or "").strip().lower()

        score = 0.0
        matched_specific_cg_token = False
        # Exact whole-query / compact-phrase boosts
        if q_norm and q_norm == title_l:
            score += 18.0
        elif q_norm and (q_norm in title_l or (q_compact and q_compact in title_c)):
            score += 12.0

        if q_norm and any(q_norm == kw or (q_compact and q_compact == _WHITESPACE_RE.sub("", kw)) for kw in keywords_l):
            score += 14.0
        elif q_norm and any(q_norm in kw or (q_compact and q_compact in _WHITESPACE_RE.sub("", kw)) for kw in keywords_l):
            score += 9.0

        if q_norm and any(q_norm == eid or q_compact == eid for eid in entry_ids_l):
            score += 12.0
            matched_specific_cg_token = True

        # Token overlap scoring
        matched_tokens = 0
        for tok in tokens:
            tok_c = _WHITESPACE_RE.sub("", tok)
            hit = False
            if tok in title_l or (tok_c and tok_c in title_c):
                score += 5.0
                hit = True
            if any(tok == kw or (tok_c and tok_c == _WHITESPACE_RE.sub("", kw)) for kw in keywords_l):
                score += 6.0
                hit = True
            elif any(tok in kw for kw in keywords_l):
                score += 3.5
                hit = True
            if any(tok == eid or tok in eid for eid in entry_ids_l):
                score += 4.5
                hit = True
                if any(tok == eid for eid in entry_ids_l):
                    matched_specific_cg_token = True
            if is_story_cg:
                if series_l and (tok == series_l or tok in series_l):
                    score += 4.0
                    hit = True
                if chapter_l and (tok == chapter_l or tok in chapter_l):
                    score += 4.0
                    hit = True
            if tok in channel_l:
                score += 2.0
                hit = True
            if tok in batch_l:
                score += 1.5
                hit = True
            if tok in note_l:
                score += 1.5
                hit = True
            if hit:
                matched_tokens += 1
                if tok not in _STORY_CG_GENERIC_TOKENS and tok_c not in _STORY_CG_GENERIC_TOKENS:
                    matched_specific_cg_token = True

        if len(tokens) > 1 and matched_tokens >= 2:
            score += matched_tokens * 2.5
            if matched_tokens == len(tokens):
                score += 4.0

        # Synonym expansion scoring (lower weight than direct token match)
        for syn in syn_tokens:
            if syn in title_l:
                score += 3.0
            elif any(syn in kw for kw in keywords_l):
                score += 2.5
            elif syn in batch_l or syn in note_l or syn in channel_l:
                score += 1.0

        if is_story_cg and (not matched_specific_cg_token or score < 12.0):
            continue

        if score > 0:
            scored.append((score, matched_tokens, idx, item))

    scored.sort(key=lambda row: (-row[0], row[2]))
    if scored and len(tokens) >= 2:
        top_score, top_matched, _, top_item = scored[0]
        top_is_cg = str(top_item.get("media_kind") or "").strip().lower() == STORY_CG_MEDIA_KIND
        if top_matched == len(tokens) and top_score >= 16.0:
            ratio = 0.72 if top_is_cg else 0.45
            cutoff = top_score * ratio
            top_series = str(top_item.get("series") or "").strip().lower()
            top_chapter = str(top_item.get("chapter") or "").strip().lower()
            filtered = []
            for row in scored:
                item = row[3]
                is_cg = str(item.get("media_kind") or "").strip().lower() == STORY_CG_MEDIA_KIND
                if top_is_cg and is_cg:
                    it_series = str(item.get("series") or "").strip().lower()
                    it_chapter = str(item.get("chapter") or "").strip().lower()
                    if (top_series and it_series != top_series) or (top_chapter and it_chapter != top_chapter):
                        continue
                if row[1] >= top_matched or row[0] >= cutoff:
                    filtered.append(row)
            scored = filtered
    return [row[3] for row in scored[:max_results]]


def queue_wiki_images(items: list[dict], max_per_turn: int = 2) -> list[dict]:
    """Queue up to `max_per_turn` unique validated images into the current turn ContextVar."""
    if max_per_turn <= 0 or not items:
        return []

    pending = pending_wiki_images.get()
    valid_unique: list[dict] = []
    seen_ids: set[str] = set()
    if pending is not None:
        for existing in pending:
            if isinstance(existing, dict):
                eid = str(existing.get("id") or "").strip()
                if eid:
                    seen_ids.add(eid)

    for item in items:
        if pending is not None and len(pending) + len(valid_unique) >= max_per_turn:
            break
        if pending is None and len(valid_unique) >= max_per_turn:
            break
        if not validate_image_item(item):
            continue
        iid = str(item.get("id") or "").strip()
        if not iid or iid in seen_ids:
            continue
        seen_ids.add(iid)
        valid_unique.append(item)

    if pending is not None and valid_unique:
        pending.extend(valid_unique)
    return valid_unique
