"""Markdown/CSV wiki loaders, normalized search field precomputation, and cache management."""

from __future__ import annotations

import csv
import re
import threading
import urllib.parse
from pathlib import Path
from typing import Optional

from engines.game_wiki import constants
from engines.game_wiki.constants import (
    _BODY_TERM_EXTRACT_RE,
    _FRONTMATTER_BLOCK_RE,
    _HANGUL_RE,
    _HANGUL_SYLLABLE_ONLY_RE,
    _SUBJECT_SPLIT_RE,
    _WHITESPACE_RE,
    logger,
)
from engines.game_wiki.fts import invalidate_fts_index
from engines.game_wiki.pack import (
    get_active_wiki_pack,
    get_generic_keywords,
    get_modifier_chapter_tokens,
    resolve_wiki_paths,
)

_WIKI_LOCK = threading.RLock()
_ATTRIBUTION_CREDIT_RE = re.compile(r"[（(]\s*(?:整理|翻譯|編輯|來源整理)\s*[：:][^）)]*[）)]")

# 快取結構：依據各 .md 與 .csv 檔案的最後修改時間 (mtime) 自動熱重載 (Hot-Reload)
_WIKI_CACHE: dict = {
    "mtimes": {},
    "entries": [],          # list[dict]
    "entries_by_id": {},    # dict[str, dict]
}
_WIKI_CACHE_VERSION: int = 0
_CACHE_PATHS: tuple[str, str, str] = ("", "", "")


def get_wiki_cache_version() -> int:
    """回傳目前知識庫快取的版本遞增計數器（供 FTS5 索引快取鍵使用）。"""
    with _WIKI_LOCK:
        return _WIKI_CACHE_VERSION

_CSV_URL_PAREN_RE = re.compile(r"\(https?://[^\)]+\)")
_CSV_TW_TAG_RE = re.compile(r"\(\s*台服\s*\)")
_CSV_NON_TW_TAG_RE = re.compile(r"\(\s*(?:韓服中文|namu|韓語|韓文)\s*\)|https?://", re.IGNORECASE)
_CSV_PROVENANCE_TAG_RE = re.compile(r"\(\s*(?:台服|韓服中文|namu|韓語|韓文)\s*\)", re.IGNORECASE)
_CSV_KEYWORD_STOPWORDS = frozenset({
    "台服", "韓服中文", "韓語", "韓文", "namu",
    "待考", "無翻譯", "全名待考", "本名待考", "自用",
})
_CSV_PART_SPLIT_RE = re.compile(r"[/（）()、,，]")
_BODY_TERM_SPLIT_RE = re.compile(r"[/（）()、,，&]")
_YAML_COMMENT_SPLIT_RE = re.compile(r"\s+#")
_RESOURCE_LINK_URL_RE = re.compile(r"(https?://\S+)$")


def _clean_csv_translation_segment(seg: str) -> str:
    """清理單一 CSV 譯名片段的來源註記與網址括號，並過濾待考／無翻譯佔位字。"""
    raw = seg.strip()
    if not raw or "<待考" in raw or "無翻譯" in raw:
        return ""
    cleaned = _CSV_URL_PAREN_RE.sub("", raw)
    cleaned = _CSV_PROVENANCE_TAG_RE.sub("", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned or "<待考" in cleaned or "無翻譯" in cleaned:
        return ""
    return cleaned


def _dedup_preserve_order(items: list[str]) -> list[str]:
    """保留原始順序並進行不分大小寫去重。"""
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _split_csv_translation_sources(
    zh_raw: str,
    row: Optional[dict] = None,
) -> tuple[list[str], list[str], str]:
    """
    將 CSV 譯名拆分為 `(台服官方譯名清單, 韓服中文圈／社群譯名清單, 主要顯示譯名)`。
    支援顯式欄位 `台服官方譯名` / `韓服中文圈慣用譯名` 及既有 `中文翻譯` 欄位格式。
    """
    tw_official_names: list[str] = []
    kr_cn_community_names: list[str] = []

    if row:
        explicit_tw_raw = (row.get("台服官方譯名") or "").strip()
        if explicit_tw_raw:
            for seg in _CSV_URL_PAREN_RE.sub("", explicit_tw_raw).split("/"):
                cleaned = _clean_csv_translation_segment(seg)
                if cleaned:
                    tw_official_names.append(cleaned)

        explicit_kr_cn_raw = (row.get("韓服中文圈慣用譯名") or "").strip()
        if explicit_kr_cn_raw:
            for seg in _CSV_URL_PAREN_RE.sub("", explicit_kr_cn_raw).split("/"):
                cleaned = _clean_csv_translation_segment(seg)
                if cleaned:
                    kr_cn_community_names.append(cleaned)

    raw_text = (zh_raw or "").strip()
    if raw_text:
        all_tw_mode = bool(_CSV_TW_TAG_RE.search(raw_text)) and not bool(_CSV_NON_TW_TAG_RE.search(raw_text))
        # 先移除內含 "/" 的 URL 括號註記，避免網址路徑被 "/" 切碎成假譯名
        url_stripped = _CSV_URL_PAREN_RE.sub("", raw_text)
        for seg in url_stripped.split("/"):
            if not seg.strip() or "<待考" in seg or "無翻譯" in seg:
                continue
            has_tw_tag = bool(_CSV_TW_TAG_RE.search(seg))
            cleaned = _clean_csv_translation_segment(seg)
            if not cleaned:
                continue
            if has_tw_tag or all_tw_mode:
                tw_official_names.append(cleaned)
            else:
                kr_cn_community_names.append(cleaned)

    tw_official_names = _dedup_preserve_order(tw_official_names)
    kr_cn_community_names = _dedup_preserve_order(kr_cn_community_names)
    primary_display = (
        " / ".join(tw_official_names)
        if tw_official_names
        else (" / ".join(kr_cn_community_names) if kr_cn_community_names else "")
    )
    return (tw_official_names, kr_cn_community_names, primary_display)


def _resolve_paths() -> tuple[Path, Path, Path]:
    """動態解析知識庫路徑，委派至 `pack.resolve_wiki_paths()` 以支援外部 pack 與 monkeypatch。"""
    paths = resolve_wiki_paths()
    return paths["entries_dir"], paths["char_csv_path"], paths["community_wiki_path"]


def _strip_outer_quotes(part: str) -> str:
    cleaned = part.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        return cleaned[1:-1].strip()
    return cleaned.strip("'\"")


def _parse_list_field(raw_val: str) -> list[str]:
    """解析 YAML 中的簡易陣列欄位，例如 [a, b, c]（支援引號內保留逗號）"""
    val = raw_val.strip()
    if val.startswith("[") and val.endswith("]"):
        val = val[1:-1]
    if not val.strip():
        return []
    items: list[str] = []
    buf: list[str] = []
    quote_char: Optional[str] = None
    for ch in val:
        if quote_char is not None:
            if ch == quote_char:
                quote_char = None
            buf.append(ch)
        else:
            if ch in ("'", '"') and not "".join(buf).strip():
                quote_char = ch
                buf.append(ch)
            elif ch == ",":
                cleaned = _strip_outer_quotes("".join(buf))
                if cleaned:
                    items.append(cleaned)
                buf = []
            else:
                buf.append(ch)
    cleaned = _strip_outer_quotes("".join(buf))
    if cleaned:
        items.append(cleaned)
    return items


def parse_resource_link(raw_item: str) -> tuple[str, str]:
    """解析 resource_links 單筆字串（格式：'<標籤> | https://...' 或純 URL），回傳 (label, url)。"""
    text = _WHITESPACE_RE.sub(" ", str(raw_item or "")).strip()
    if not text:
        return ("", "")
    m = _RESOURCE_LINK_URL_RE.search(text)
    if not m:
        return ("", "")
    url = m.group(1).strip()
    if not url or any(ch.isspace() for ch in url):
        return ("", "")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ("", "")
    label = text[: m.start()].strip().rstrip("|｜:：- ").strip()
    if not label:
        host = parsed.netloc.lower()
        if "youtube.com" in host or "youtu.be" in host:
            label = "🎬 影片攻略"
        elif "discord.com" in host:
            label = "💬 站內圖文攻略"
        elif "facebook.com" in host or host == "fb.com" or host.endswith(".fb.com"):
            label = "📘 FB 社團攻略"
        elif "cafe.naver.com" in host:
            label = "☕ Naver Cafe 原文"
        else:
            label = "🔗 相關攻略"
    return (label, url)


def _build_entry_search_index(
    entry: dict,
    generic_keywords: Optional[set[str]] = None,
    modifier_tokens: Optional[set[str]] = None,
) -> dict:
    """於載入階段預先計算正規化檢索欄位，避免每次搜尋對全部條目重複執行正則表達式與字串清洗。"""
    if generic_keywords is None:
        generic_keywords = get_generic_keywords()
    if modifier_tokens is None:
        modifier_tokens = get_modifier_chapter_tokens()

    name_zh_lower = (entry.get("name_zh") or "").lower()
    name_kr_lower = (entry.get("name_kr") or "").lower()
    subject_lower = (entry.get("subject") or "").strip().lower()
    body = entry.get("body") or ""
    body_lower = _ATTRIBUTION_CREDIT_RE.sub("", body).lower()
    keywords = entry.get("keywords") or []
    aspects = entry.get("aspects") or []

    name_zh_compact = _WHITESPACE_RE.sub("", name_zh_lower)
    name_kr_compact = _WHITESPACE_RE.sub("", name_kr_lower)
    subject_compact = _WHITESPACE_RE.sub("", subject_lower)

    keywords_lower: list[str] = []
    keywords_compact: list[str] = []
    keywords_index: list[tuple[str, str, bool, bool, bool]] = []
    for kw in keywords:
        kw_l = str(kw).lower()
        kw_c = _WHITESPACE_RE.sub("", kw_l)
        keywords_lower.append(kw_l)
        keywords_compact.append(kw_c)
        if not kw_l or (len(kw_l) == 1 and ord(kw_l[0]) < 0xAC00):
            continue
        is_generic = kw_l in generic_keywords or kw_l in modifier_tokens
        is_short_ascii = kw_l.isascii() and kw_l.isalnum() and len(kw_l) <= 3
        has_hangul = bool(_HANGUL_RE.search(kw_l))
        keywords_index.append((kw_l, kw_c, is_generic, is_short_ascii, has_hangul))

    aspects_pairs: list[tuple[str, str]] = []
    aspects_compact: list[str] = []
    for asp in aspects:
        asp_s = str(asp).strip().lower()
        if not asp_s:
            continue
        aspects_compact.append(_WHITESPACE_RE.sub("", asp_s))
        if len(asp_s) >= 2:
            aspects_pairs.append((asp_s, asp_s.replace(" ", "")))

    subject_parts: list[tuple[str, str]] = []
    if subject_lower:
        parts = [p.strip() for p in _SUBJECT_SPLIT_RE.split(subject_lower) if len(p.strip()) >= 2]
        if not parts:
            parts = [subject_lower]
        subject_parts = [(sp, sp.replace(" ", "")) for sp in parts]

    header_parts = [
        name_zh_compact,
        name_kr_compact,
        subject_compact,
        *aspects_compact,
        *(kc for kc in keywords_compact if kc),
    ]
    header_compact = " ".join(p for p in header_parts if p)

    entry["name_zh_compact"] = name_zh_compact
    entry["name_kr_compact"] = name_kr_compact
    entry["subject_compact"] = subject_compact
    entry["subject_parts"] = subject_parts
    entry["keywords_lower"] = keywords_lower
    entry["keywords_compact"] = keywords_compact
    entry["_keywords_index"] = keywords_index
    entry["aspects_pairs"] = aspects_pairs
    entry["aspects_compact"] = aspects_compact
    entry["body_lower"] = body_lower
    entry["body_no_de"] = body_lower.replace("的", "")
    entry["body_compact"] = _WHITESPACE_RE.sub("", body_lower)
    entry["header_compact"] = header_compact
    entry["is_mega_glossary"] = len(keywords) >= 35 and len(body) >= 1500
    return entry


def _parse_markdown_wiki_file(
    file_path: Path,
    *,
    pack: Optional[dict] = None,
    generic_keywords: Optional[set[str]] = None,
    modifier_tokens: Optional[set[str]] = None,
) -> list[dict]:
    """
    解析單一知識庫 `.md` 檔案中的結構化條目。
    支援標準 YAML Frontmatter（含可選 `images` 欄位），並自動確保每個條目皆具備 Contextual Retrieval 全知脈絡標頭。
    """
    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception as e:
        logger.error(f"❌ 讀取知識庫檔案失敗 ({file_path.name}): {e}")
        return []

    matches = list(_FRONTMATTER_BLOCK_RE.finditer(content))
    if not matches:
        return []

    if pack is None:
        pack = get_active_wiki_pack()
    categories = pack.get("categories") or constants.CATEGORY_LABELS
    header_prefix = str(pack.get("header_prefix") or "").strip()
    display_title = str(pack.get("display_title") or pack.get("pack_name") or "").strip()
    prefix_part = header_prefix or (display_title if display_title and display_title != "社群知識庫" else "")

    parsed_entries: list[dict] = []
    for idx, match in enumerate(matches):
        yaml_block = match.group(1)
        body_start = match.end()
        body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
        body_text = content[body_start:body_end].strip()

        meta: dict[str, str | list[str]] = {
            "id": "",
            "category": file_path.stem,
            "name_zh": "",
            "name_kr": "",
            "name_tw": "",
            "name_kr_cn": "",
            "timeline": "",
            "series": "",
            "chapter": "",
            "subject": "",
            "aspects": [],
            "source": "",
            "updated_at": "",
            "freshness": "stable",
            "guide_url": "",
            "resource_links": [],
            "images": [],
            "image_paths": [],
            "supersedes": [],
            "keywords": [],
            "related_ids": [],
            "source_file": file_path.name,
        }

        for line in yaml_block.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k = k.strip().lower()
            v = v.strip()
            if "#" in v and "http" not in v.lower():
                v = _YAML_COMMENT_SPLIT_RE.split(v, maxsplit=1)[0].strip()
            if k in (
                "keywords", "related_ids", "aspects", "supersedes",
                "resource_links", "images", "image_paths",
            ):
                meta[k] = _parse_list_field(v)
            elif k in (
                "id", "category", "name_zh", "name_kr", "name_tw", "name_kr_cn",
                "timeline", "series", "chapter", "subject",
                "source", "updated_at", "freshness", "guide_url",
            ):
                meta[k] = v.strip("'\"")

        entry_id = str(meta["id"]).strip()
        if not entry_id:
            continue

        cat = str(meta["category"]).strip()
        cat_label = categories.get(cat, cat)
        name_zh = str(meta["name_zh"]).strip()
        name_kr = str(meta["name_kr"]).strip()
        name_tw = str(meta["name_tw"]).strip()
        name_kr_cn = str(meta["name_kr_cn"]).strip()
        timeline = str(meta["timeline"]).strip().lower()
        series = str(meta["series"]).strip().lower()
        chapter = str(meta["chapter"]).strip().lower()
        subject = str(meta["subject"]).strip()
        aspects = list(meta["aspects"]) if isinstance(meta["aspects"], list) else []
        source = str(meta["source"]).strip()
        updated_at = str(meta["updated_at"]).strip()
        freshness = str(meta["freshness"]).strip().lower() or "stable"
        guide_url = str(meta["guide_url"]).strip()
        supersedes = list(meta["supersedes"]) if isinstance(meta["supersedes"], list) else []
        images_raw = list(meta["images"]) if isinstance(meta["images"], list) else []
        image_paths_raw = list(meta["image_paths"]) if isinstance(meta["image_paths"], list) else []
        if images_raw and not image_paths_raw:
            image_paths_raw = list(images_raw)
        elif image_paths_raw and not images_raw:
            images_raw = list(image_paths_raw)

        first_line = body_text.splitlines()[0] if body_text else ""
        if not (first_line.startswith("【") and "】" in first_line):
            kr_part = f" ({name_kr})" if name_kr and name_kr not in name_zh else ""
            meta_tags: list[str] = []
            if timeline == "classic":
                meta_tags.append("版本：經典原版 (Classic)")
            elif timeline == "reboot":
                meta_tags.append("版本：重製版 (Reboot)")
            elif timeline == "au":
                meta_tags.append("版本：平行世界 (AU)")
            if source and updated_at:
                meta_tags.append(f"來源：{source}｜基準：{updated_at}")
            elif source:
                meta_tags.append(f"來源：{source}")
            elif updated_at:
                meta_tags.append(f"基準：{updated_at}")
            meta_suffix = f"｜{'｜'.join(meta_tags)}" if meta_tags else ""
            if prefix_part:
                header = f"【{prefix_part}[{cat_label}] — {name_zh}{kr_part}{meta_suffix}】"
            else:
                header = f"【[{cat_label}] — {name_zh}{kr_part}{meta_suffix}】"
            body_text = f"{header}\n{body_text}"

        raw_kws = list(meta["keywords"]) if isinstance(meta["keywords"], list) else []
        for extra in (name_zh, name_kr, name_tw, name_kr_cn, subject):
            if extra:
                raw_kws.append(extra)
                for sub in _SUBJECT_SPLIT_RE.split(extra):
                    sub_clean = sub.strip()
                    if len(sub_clean) >= 2:
                        raw_kws.append(sub_clean)
        for asp in aspects:
            asp_clean = str(asp).strip()
            if len(asp_clean) >= 2:
                raw_kws.append(asp_clean)

        # 自動從內文 (body_text) 提取粗體專有名詞與引號內專有名詞加入索引，大幅提升子模式與機制的召回率
        for m_term in _BODY_TERM_EXTRACT_RE.findall(body_text):
            for t_part in m_term:
                if t_part:
                    for sub in _BODY_TERM_SPLIT_RE.split(t_part):
                        sc = sub.strip()
                        if 2 <= len(sc) <= 15:
                            raw_kws.append(sc)

        dedup_kws: list[str] = []
        seen_lower: set[str] = set()
        for kw in raw_kws:
            kw_s = kw.strip()
            if not kw_s:
                continue
            kw_l = kw_s.lower()
            if kw_l not in seen_lower:
                seen_lower.add(kw_l)
                dedup_kws.append(kw_s)

        entry = {
            "id": entry_id,
            "category": cat,
            "category_label": cat_label,
            "name_zh": name_zh,
            "name_kr": name_kr,
            "name_tw": name_tw,
            "name_kr_cn": name_kr_cn,
            "timeline": timeline,
            "series": series,
            "chapter": chapter,
            "subject": subject,
            "aspects": aspects,
            "source": source,
            "updated_at": updated_at,
            "freshness": freshness,
            "guide_url": guide_url,
            "resource_links": list(meta["resource_links"]) if isinstance(meta["resource_links"], list) else [],
            "images": images_raw,
            "image_paths": image_paths_raw,
            "supersedes": supersedes,
            "superseded_by": [],
            "keywords": dedup_kws,
            "related_ids": list(meta["related_ids"]) if isinstance(meta["related_ids"], list) else [],
            "body": body_text,
            "source_file": file_path.name,
        }
        parsed_entries.append(
            _build_entry_search_index(
                entry,
                generic_keywords=generic_keywords,
                modifier_tokens=modifier_tokens,
            )
        )

    return parsed_entries


def _load_character_csv_entries(
    csv_path: Path,
    *,
    pack: Optional[dict] = None,
    generic_keywords: Optional[set[str]] = None,
    modifier_tokens: Optional[set[str]] = None,
) -> list[dict]:
    """
    載入台韓服官方與社群常用角色譯名對照表 (character_translations_tw.csv)，
    讓全部角色的韓文原名、台服官方譯名、韓服中文圈譯名、外觀特徵與玩家俗稱皆可被精準檢索與區分。
    """
    if not csv_path.exists():
        return []
    if pack is None:
        pack = get_active_wiki_pack()
    categories = pack.get("categories") or constants.CATEGORY_LABELS
    header_prefix = str(pack.get("header_prefix") or "").strip()
    cat_label = categories.get("character_dict", "譯名與角色對照表")

    entries: list[dict] = []
    try:
        with open(csv_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for idx, row in enumerate(reader, start=1):
                kr_raw = (row.get("角色名 (韓文)") or "").strip()
                zh_raw = (row.get("中文翻譯") or "").strip()
                memo = (row.get("備註 (自用)") or "").strip()
                nick = (row.get("稱呼（大眾）") or "").strip()
                role_identity = (row.get("身分") or "").strip()
                if not kr_raw:
                    continue

                tw_official_names, kr_cn_community_names, primary_display = _split_csv_translation_sources(
                    zh_raw, row=row
                )

                # 清理如 "(台服)" 或網址註記，提取乾淨譯名與關鍵詞供檢索
                zh_clean = _CSV_URL_PAREN_RE.sub("", zh_raw).strip()
                explicit_tokens = " / ".join(tw_official_names + kr_cn_community_names)
                kws: list[str] = [kr_raw]
                for part in _CSV_PART_SPLIT_RE.split(f"{kr_raw}/{zh_clean}/{explicit_tokens}/{nick}/{memo}"):
                    p = part.strip()
                    if p and p.lower() not in _CSV_KEYWORD_STOPWORDS and "<待考" not in p:
                        if len(p) >= 2 or _HANGUL_SYLLABLE_ONLY_RE.search(p):
                            kws.append(p)

                dedup_kws = _dedup_preserve_order(kws)

                disp_zh = primary_display or f"{kr_raw}（暫無中文譯名，俗稱：{memo or nick}）"
                name_tw_str = " / ".join(tw_official_names)
                name_kr_cn_str = " / ".join(kr_cn_community_names)
                header_line = (
                    f"【{header_prefix}[{cat_label}] — {disp_zh}（韓文：{kr_raw}）】"
                    if header_prefix
                    else f"【角色與譯名對照 — {disp_zh}（原文：{kr_raw}）】"
                )
                body_lines = [
                    header_line,
                    (
                        f"- **🇹🇼 台服官方譯名**：{name_tw_str}"
                        if tw_official_names
                        else "- **🇹🇼 台服官方譯名**：（暫無收錄台服官方譯名）"
                    ),
                ]
                if kr_cn_community_names:
                    body_lines.append(f"- **🇰🇷 韓服中文圈／社群譯名**：{name_kr_cn_str}")
                if nick:
                    body_lines.append(f"- **玩家常用暱稱／俗稱**：{nick}")
                if memo:
                    body_lines.append(f"- **外觀特徵與角色定位**：{memo}")
                if role_identity:
                    body_lines.append(f"- **班級／所屬身分**：{role_identity}")

                entry = {
                    "id": f"char_csv_{idx}",
                    "category": "character_dict",
                    "category_label": cat_label,
                    "name_zh": disp_zh,
                    "name_kr": kr_raw,
                    "name_tw": name_tw_str,
                    "name_kr_cn": name_kr_cn_str,
                    "timeline": "common",
                    "series": "",
                    "chapter": "",
                    "subject": disp_zh,
                    "aspects": [],
                    "source": "台韓服角色譯名對照表",
                    "updated_at": "",
                    "freshness": "stable",
                    "guide_url": "",
                    "resource_links": [],
                    "images": [],
                    "image_paths": [],
                    "supersedes": [],
                    "superseded_by": [],
                    "keywords": dedup_kws,
                    "related_ids": [],
                    "body": "\n".join(body_lines),
                    "source_file": csv_path.name,
                }
                entries.append(
                    _build_entry_search_index(
                        entry,
                        generic_keywords=generic_keywords,
                        modifier_tokens=modifier_tokens,
                    )
                )
    except Exception as e:
        logger.error(f"❌ 讀取角色譯名 CSV 失敗 ({csv_path.name}): {e}")
    return entries


_parse_character_csv_file = _load_character_csv_entries


def load_wiki_entries(force_reload: bool = False) -> list[dict]:
    """
    載入並快取目前生效 pack 的 `*.md` 與角色譯名 CSV 所有知識庫條目。
    當偵測到任何檔案修改時間 (mtime) 或 pack_root 變更時自動熱重載，無須重啟 Bot。
    """
    global _CACHE_PATHS, _WIKI_CACHE_VERSION
    with _WIKI_LOCK:
        paths = resolve_wiki_paths()
        pack_root: Path = paths["pack_root"]
        wiki_dir: Path = paths["entries_dir"]
        char_csv_path: Path = paths["char_csv_path"]
        pack_json_path: Path = paths["pack_json_path"]
        current_paths = (str(pack_root), str(wiki_dir), str(char_csv_path))

        if not wiki_dir.exists():
            if _CACHE_PATHS != current_paths or _WIKI_CACHE["entries"]:
                _WIKI_CACHE["mtimes"] = {}
                _WIKI_CACHE["entries"] = []
                _WIKI_CACHE["entries_by_id"] = {}
                _CACHE_PATHS = current_paths
                _WIKI_CACHE_VERSION += 1
                invalidate_fts_index()
            return []

        md_files = sorted(wiki_dir.glob("*.md"))
        current_mtimes: dict[str, float] = {}
        for f in md_files:
            try:
                current_mtimes[f.name] = f.stat().st_mtime
            except OSError:
                pass
        if char_csv_path.exists():
            try:
                current_mtimes[char_csv_path.name] = char_csv_path.stat().st_mtime
            except OSError:
                pass
        if pack_json_path.is_file():
            try:
                current_mtimes["__wiki_pack__.json"] = pack_json_path.stat().st_mtime
            except OSError:
                pass

        if (
            not force_reload
            and _WIKI_CACHE["entries"]
            and _CACHE_PATHS == current_paths
            and current_mtimes == _WIKI_CACHE["mtimes"]
        ):
            return list(_WIKI_CACHE["entries"])

        pack = get_active_wiki_pack()
        generic_keywords = get_generic_keywords()
        modifier_tokens = get_modifier_chapter_tokens()

        all_entries: list[dict] = []
        by_id: dict[str, dict] = {}
        for f in md_files:
            file_entries = _parse_markdown_wiki_file(
                f,
                pack=pack,
                generic_keywords=generic_keywords,
                modifier_tokens=modifier_tokens,
            )
            for item in file_entries:
                all_entries.append(item)
                by_id[item["id"]] = item

        csv_entries = _load_character_csv_entries(
            char_csv_path,
            pack=pack,
            generic_keywords=generic_keywords,
            modifier_tokens=modifier_tokens,
        )
        for item in csv_entries:
            all_entries.append(item)
            by_id[item["id"]] = item

        superseded_by_map: dict[str, list[str]] = {}
        for item in all_entries:
            for old_id in item.get("supersedes", []):
                oid_l = str(old_id).strip().lower()
                if oid_l:
                    superseded_by_map.setdefault(oid_l, []).append(item["id"])
        for item in all_entries:
            item["superseded_by"] = superseded_by_map.get(item["id"].lower(), [])

        _WIKI_CACHE["mtimes"] = current_mtimes
        _WIKI_CACHE["entries"] = all_entries
        _WIKI_CACHE["entries_by_id"] = by_id
        _CACHE_PATHS = current_paths
        _WIKI_CACHE_VERSION += 1
        invalidate_fts_index()
        display_title = str(pack.get("display_title") or pack.get("pack_name") or "社群知識庫")
        logger.info(
            f"📚 已載入 {display_title} Contextual-LightRAG 知識庫：共 {len(all_entries)} 個條目 "
            f"({len(md_files)} 個 Markdown 檔 + {len(csv_entries)} 筆譯名對照)"
        )
        return list(all_entries)


def get_wiki_stats() -> dict:
    """回傳知識庫各分類統計資訊"""
    with _WIKI_LOCK:
        entries = load_wiki_entries()
        counts: dict[str, int] = {}
        active_total = 0
        superseded_count = 0
        for e in entries:
            if e.get("superseded_by"):
                superseded_count += 1
                continue
            active_total += 1
            cat = e["category"]
            counts[cat] = counts.get(cat, 0) + 1
        return {
            "total": active_total,
            "by_category": counts,
            "superseded_count": superseded_count,
        }


def list_wiki_entries_by_category(category_key: Optional[str] = None) -> list[dict]:
    """依分類回傳所有有效（未被覆寫）的知識庫條目。"""
    entries = [e for e in load_wiki_entries() if not e.get("superseded_by")]
    if category_key:
        entries = [e for e in entries if e.get("category") == category_key]
    entries.sort(key=lambda e: ((e.get("name_zh") or e["id"]), e["id"]))
    return entries
