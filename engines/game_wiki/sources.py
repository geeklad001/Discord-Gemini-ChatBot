"""Resolve cited resources against the active pack's optional offline catalog."""
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from engines.game_wiki.loader import parse_resource_link
from engines.game_wiki.pack import resolve_wiki_paths


@dataclass(frozen=True)
class OnlineSource:
    url: str = ""
    title: str = ""
    platform: str = ""
    kind: str = "other"
    article_id: str = ""
    published_at: str = ""
    summary: str = ""
    availability: str = "unchecked"
    last_checked_at: str = ""


_ONIMOBILE = re.compile(r"/(?:onimobile|f-e/cafes/27131930/articles)/([0-9]{6,10})/?")
_PRIVATE = re.compile(r"(?i)\.(?:md|txt|csv|jsonl?|py|log|sqlite|db)\b|https?://|[\\<>]|\b[A-Za-z]:/")
_PLATFORMS = {
    "cafe.naver.com": ("Naver Cafe", "other"),
    "namu.wiki": ("Namuwiki", "encyclopedia"),
    "youtube.com": ("YouTube", "video"),
    "youtu.be": ("YouTube", "video"),
    "facebook.com": ("Facebook", "other"),
    "discord.com": ("Discord", "guide"),
    "notion.site": ("Notion", "guide"),
    "notion.com": ("Notion", "guide"),
    "gnn.gamer.com.tw": ("巴哈姆特 GNN", "other"),
}
_KINDS = {"other", "official_notice", "community_guide", "encyclopedia", "video", "guide"}
_STATES = {"unchecked", "available", "restricted", "temporary", "removed"}


def _clean(value) -> str:
    if not isinstance(value, str) or _PRIVATE.search(value):
        return ""
    return " ".join(value.split())


def _onimobile_id(url: str) -> str:
    parts = urlsplit(url)
    match = _ONIMOBILE.fullmatch(parts.path)
    if match and parts.netloc.lower() == "cafe.naver.com" and parts.scheme in ("http", "https"):
        return match[1]
    return ""


@lru_cache(maxsize=2)
def _read_catalog(path: Path, mtime_ns: int, size: int) -> dict[str, dict]:
    """Index exact URLs plus explicitly mapped Onimobile IDs. No web access."""
    if size > 16 * 1024 * 1024:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    index = {}
    for key, row in data.items():
        if not isinstance(row, dict):
            continue
        url = row.get("url")
        if not isinstance(url, str) or len(url) > 1500 or re.search(r"[\s\\<>\x00-\x1f\x7f]", url):
            continue
        try:
            article = _onimobile_id(url)
        except ValueError:
            continue
        if article and str(row.get("article_id")) == article and key == f"naver_onimobile_{article}":
            index[f"Naver Cafe #{article}"] = row
        if url:
            index[url] = row
    return index


def load_catalog() -> dict[str, dict]:
    path = resolve_wiki_paths()["pack_root"] / "source_catalog.json"
    try:
        stat = path.stat()
    except OSError:
        return {}
    return _read_catalog(path, stat.st_mtime_ns, stat.st_size)


def resolve_sources(entry: dict, visible: tuple[str, ...], catalog: dict[str, dict]) -> tuple[OnlineSource, ...]:
    """Labels may enrich a visible reference, but never introduce an unseen one."""
    labels = {}
    for item in entry.get("resource_links") or ():
        try:
            label, url = parse_resource_link(item)
        except ValueError:
            continue
        if url:
            labels[url] = _clean(label)

    result = []
    for ref in visible:
        bare = ref.startswith("Naver Cafe #")
        article = ref.split("#")[1] if bare else _onimobile_id(ref)
        row = catalog.get(ref) or catalog.get(f"Naver Cafe #{article}", {})
        url = row.get("url", "") if bare else ref
        host = urlsplit(url).hostname or ""
        platform, kind = next((info for suffix, info in _PLATFORMS.items()
                               if host == suffix or host.endswith("." + suffix)), (host, "other"))
        title = _clean(row.get("title_zh")) or labels.get(url) or _clean(row.get("title_original"))
        summary = _clean(row.get("summary_zh"))
        topic = _clean(entry.get("name_zh"))
        if not title and topic and topic != entry.get("id"):
            title = f"{topic}相關資料"
            if summary == f"相關主題：{topic}":
                summary = ""
        # Remove redundant type icons already supplied by the panel.
        title = re.sub(r"^(?:🎬|☕|📘|🔗|▶|💬|📰|📖|📺|📄)️?\s*", "", title)
        category = _clean(row.get("type"))
        state = _clean(row.get("availability"))
        result.append(OnlineSource(
            url=url, article_id=article, title=title, platform=platform or "Naver Cafe",
            kind=category if category in _KINDS else kind,
            published_at=_clean(row.get("published_at")), summary=summary,
            availability=state if state in _STATES else "unchecked",
            last_checked_at=_clean(row.get("last_checked_at")),
        ))
    return tuple(result)
