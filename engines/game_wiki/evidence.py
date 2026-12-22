"""Retain only references delivered to this turn, including lookups in worker threads."""
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from engines.game_wiki.sources import OnlineSource, load_catalog, resolve_sources

_URL = re.compile(r"""https?://[^\s<>「」【】｜，、。；（）"'`]+""", re.I)
_NAVER = re.compile(r"Naver\s+Cafe\s*[(（]?\s*([0-9]{6,10}(?:\s*[,，、/／]\s*[0-9]{6,10})*)(?![0-9])", re.I)


def _online_sources(entry: dict, rendered: str) -> tuple[str, ...]:
    """Only cite visible links and explicitly attributed article IDs, never raw metadata."""
    if entry.get("category") == "community_contrib" or "<untrusted_community_note>" in rendered:
        return ()
    sources = {}
    for match in _URL.finditer(rendered):
        url = match.group().rstrip(".,;!]")
        if url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        if len(url) > 1500 or re.search(r"[\\\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", url):
            continue
        try:
            parsed = urlsplit(url)
            host = parsed.hostname or ""
            if parsed.username is not None or parsed.port not in (None, 80, 443):
                continue
        except ValueError:
            continue
        if not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", host) or host.endswith((".local", ".localhost", ".internal")):
            continue
        sources[url] = None

    source = str(entry.get("source") or "")
    if source and source in rendered:
        for group in _NAVER.findall(source):
            for article in re.findall(r"[0-9]{6,10}", group):
                sources[f"Naver Cafe #{article}"] = None
    return tuple(sources)


@dataclass(frozen=True)
class Reference:
    resources: tuple[OnlineSource, ...]
    updated: str
    volatile: bool
    replaces: tuple[str, ...]
    kind: str


@dataclass
class Evidence:
    entries: dict[str, Reference] = field(default_factory=dict)
    missed: bool = False
    dynamic: bool = False
    _catalog: dict | None = field(default=None, init=False, repr=False)

    def record(self, entry: dict, kind: str, rendered: str):
        uid = str(entry.get("id") or "").strip()
        if not uid:
            return
        prior = self.entries.get(uid)
        sources = () if kind == "hotfix" else _online_sources(entry, rendered)
        if sources and self._catalog is None:
            self._catalog = load_catalog()
        resources = resolve_sources(entry, sources, self._catalog or {}) if sources else ()
        if prior:
            resources = tuple(dict.fromkeys(prior.resources + resources))
            if prior.kind != "related":
                kind = prior.kind
        self.entries[uid] = Reference(
            resources, str(entry.get("updated_at") or ""), entry.get("freshness") == "volatile",
            tuple(entry.get("supersedes") or ()), kind,
        )

    @property
    def resources(self) -> list[OnlineSource]:
        unique = {}
        for ref in self.entries.values():
            for item in ref.resources:
                key = item.article_id or item.url
                if key not in unique or (not unique[key].url and item.url):
                    unique[key] = item
        return list(unique.values())

    @property
    def sources(self) -> list[str]:
        return [item.url or f"Naver Cafe #{item.article_id}" for item in self.resources]

    @property
    def status(self):
        if any(set(ref.replaces).intersection(self.entries) for ref in self.entries.values()):
            return "🟠 存在版本差異"
        if any(r.kind != "related" and (not r.volatile or r.updated) for r in self.entries.values()):
            return "🟢 直接收錄"
        if self.entries or self.dynamic:
            return "🟡 間接參考或缺少版本基準"
        return "⚪ 尚未收錄"


current_evidence: ContextVar[Evidence | None] = ContextVar("wiki_evidence", default=None)
