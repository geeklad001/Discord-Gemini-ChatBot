"""Retain only references delivered to this turn, including lookups in worker threads."""
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from engines.game_wiki.pack import get_generic_keywords, get_modifier_chapter_tokens
from engines.game_wiki.sources import OnlineSource, _onimobile_id, load_catalog, resolve_sources

_URL = re.compile(r"""https?://[^\s<>「」【】｜，、。；（）"'`]+""", re.I)
_NAVER = re.compile(r"Naver\s+Cafe\s*[(（]?\s*([0-9]{6,10}(?:\s*[,，、/／]\s*[0-9]{6,10})*)(?![0-9])", re.I)
_YT_ID = re.compile(r"(?:youtube\.com/(?:watch\?[^#\s]*\bv=|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])", re.I)
_UNTRUSTED_BLOCK_RE = re.compile(r"<untrusted_community_note>.*?</untrusted_community_note>", re.S | re.I)
_TERM_SPLIT_RE = re.compile(r"[\s/（）()、,，&與和及・·：:|｜]+")
_BOLD_RE = re.compile(r"\*\*([^*\n]{2,24})\*\*")
_QUOTED_RE = re.compile(r"(?:「([^」\n]{2,20})」|〈([^〉\n]{2,20})〉|《([^》\n]{2,20})》|`([^`\n]{2,20})`)")
_CARD_ROW_RE = re.compile(r"(?m)^-\s+[^｜\n]{1,6}｜([^｜\n]{2,18})｜")
_NUMBER_TERM_RE = re.compile(r"(?<![A-Za-z0-9.])(?:20[1-3]\d|\d{1,3}(?:,\d{3})+|\d{2,3}\.\d{1,2}|\d{4,6})(?![A-Za-z0-9.])")
_PRIVATE_TERM_RE = re.compile(r"(?i)https?://|\.(?:md|txt|csv|jsonl?|py|ya?ml)\b")
_ATTRIBUTION_CREDIT_RE = re.compile(r"[（(]\s*(?:整理|翻譯|編輯|來源整理)\s*[：:][^）)]*[）)]")
_WS_RE = re.compile(r"\s+")

_BOILERPLATE_MARKERS = (
    "\n- 📌 **時效提醒**",
    "\n- 🔗 **攻略影片與文章導覽**",
    "\n- 📍 **伺服器站內圖文攻略導覽**",
    "\n- 🏷️ **譯名口徑對照**",
    "\n└ `ID:",
)
_KIND_PRIORITY = {
    "verified": 4,
    "lookup": 3,
    "lore": 2,
    "slang": 1,
    "hotfix": 1,
    "related": 0,
}
_FIXED_STOP_TERMS = frozenset({
    "攻略", "模式", "介紹", "總覽", "機制", "資料", "版本", "整理", "實戰", "相關",
    "提醒", "備註", "來源", "基準", "基本規則", "核心機制", "詳細說明", "常見語境",
    "角色", "劇情", "故事", "歷史", "台灣", "韓國", "中文", "韓文", "英文", "官方",
    "社群", "玩家", "影片", "教學", "參考", "連結", "網址", "清單", "索引", "目錄",
    "防誤判提醒", "時效提醒", "相關資料", "目前", "最新", "詳細", "重點", "說明",
})


def _extract_urls(text: str) -> tuple[str, ...]:
    urls: dict[str, None] = {}
    for match in _URL.finditer(text or ""):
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
        urls[url] = None
    return tuple(urls)


def _extract_yt_id(url: str) -> str:
    match = _YT_ID.search(url or "")
    return match.group(1) if match else ""


def _strip_rag_boilerplate(rendered: str) -> str:
    text = _UNTRUSTED_BLOCK_RE.sub("", rendered or "")
    cut = len(text)
    for marker in _BOILERPLATE_MARKERS:
        pos = text.find(marker)
        if pos != -1 and pos < cut:
            cut = pos
    return text[:cut]


def _extract_match_terms(entry: dict, rendered: str, kind: str) -> tuple[str, ...]:
    if kind == "hotfix" or entry.get("category") == "community_contrib":
        return ()
    try:
        stopwords = set(_FIXED_STOP_TERMS)
        stopwords.update(s.lower() for s in get_generic_keywords())
        stopwords.update(s.lower() for s in get_modifier_chapter_tokens())
    except Exception:
        stopwords = set(_FIXED_STOP_TERMS)

    raw_terms: list[str] = []
    for field_name in ("keywords", "aspects"):
        vals = entry.get(field_name) or ()
        if isinstance(vals, (list, tuple)):
            raw_terms.extend(str(v) for v in vals if v)
    for field_name in ("name_zh", "name_kr", "name_tw", "name_kr_cn", "subject"):
        val = _ATTRIBUTION_CREDIT_RE.sub("", str(entry.get(field_name) or "")).strip()
        if val:
            raw_terms.extend(_TERM_SPLIT_RE.split(val))

    clean_body = _ATTRIBUTION_CREDIT_RE.sub("", _strip_rag_boilerplate(rendered))
    for m in _BOLD_RE.finditer(clean_body):
        raw_terms.append(m.group(1))
    for m in _QUOTED_RE.finditer(clean_body):
        raw_terms.append(next(g for g in m.groups() if g))
    for m in _CARD_ROW_RE.finditer(clean_body):
        raw_terms.append(m.group(1))
    for m in _NUMBER_TERM_RE.finditer(clean_body):
        raw_terms.append(m.group(0))

    terms: dict[str, None] = {}
    for raw in raw_terms:
        t = _WS_RE.sub(" ", raw.strip()).strip("・·-—:：()（）[]「」『』《》〈〉").lower()
        if len(t) < 2 or len(t) > 24 or t in stopwords:
            continue
        if _PRIVATE_TERM_RE.search(t):
            continue
        if t.isdigit() and len(t) < 4:
            continue
        if t.isascii() and len(t) == 2 and t.isalpha() and t in (
            "ep", "ch", "vs", "id", "ok", "no", "hp", "mp", "cd", "rk",
            "au", "fb", "yt", "kr", "tw", "zh", "cn", "jp", "en",
        ):
            continue
        terms[t] = None
        if len(terms) >= 80:
            break
    return tuple(terms)


def _term_in_reply(term: str, reply_lower: str, reply_compact: str, reply_no_de: str) -> bool:
    if not term:
        return False
    if term.isascii() and len(term) <= 3 and re.fullmatch(r"[a-z0-9]+", term):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", reply_lower))
    if term in reply_lower:
        return True
    term_compact = _WS_RE.sub("", term)
    if len(term_compact) >= 2 and term_compact in reply_compact:
        return True
    term_no_de = term_compact.replace("的", "")
    if len(term_no_de) >= 3 and term_no_de in reply_no_de:
        return True
    return False


def _online_sources(entry: dict, rendered: str) -> tuple[str, ...]:
    """Only cite visible links and explicitly attributed article IDs, never raw metadata."""
    if entry.get("category") == "community_contrib" or "<untrusted_community_note>" in rendered:
        return ()
    sources = {url: None for url in _extract_urls(rendered)}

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
    score: float = 0.0
    title: str = ""
    match_terms: tuple[str, ...] = ()
    order: int = 0


@dataclass
class Evidence:
    entries: dict[str, Reference] = field(default_factory=dict)
    missed: bool = False
    dynamic: bool = False
    _catalog: dict | None = field(default=None, init=False, repr=False)
    _next_order: int = field(default=0, init=False, repr=False)
    _selected_ids: list[str] | None = field(default=None, init=False, repr=False)
    _aligned: bool = field(default=False, init=False, repr=False)
    _cited_urls: frozenset[str] = field(default_factory=frozenset, init=False, repr=False)
    _cited_articles: frozenset[str] = field(default_factory=frozenset, init=False, repr=False)
    _cited_yt_ids: frozenset[str] = field(default_factory=frozenset, init=False, repr=False)

    def record(self, entry: dict, kind: str, rendered: str, *, score: float = 0.0):
        uid = str(entry.get("id") or "").strip()
        if not uid:
            return
        prior = self.entries.get(uid)
        sources = () if kind == "hotfix" else _online_sources(entry, rendered)
        if sources and self._catalog is None:
            self._catalog = load_catalog()
        resources = resolve_sources(entry, sources, self._catalog or {}) if sources else ()
        title = str(entry.get("name_zh") or "").strip()
        terms = _extract_match_terms(entry, rendered, kind)
        score_val = float(score or 0.0)
        if prior:
            resources = tuple(dict.fromkeys(prior.resources + resources))
            if _KIND_PRIORITY.get(kind, 0) <= _KIND_PRIORITY.get(prior.kind, 0):
                kind = prior.kind
            score_val = max(prior.score, score_val)
            title = title or prior.title
            terms = tuple(dict.fromkeys(prior.match_terms + terms))[:80]
            order = prior.order
        else:
            order = self._next_order
            self._next_order += 1
        self.entries[uid] = Reference(
            resources, str(entry.get("updated_at") or ""), entry.get("freshness") == "volatile",
            tuple(entry.get("supersedes") or ()), kind,
            score=score_val, title=title, match_terms=terms, order=order,
        )
        self._selected_ids = None
        self._aligned = False

    def is_cited(self, source: OnlineSource) -> bool:
        if source.url and source.url in self._cited_urls:
            return True
        if source.article_id and source.article_id in self._cited_articles:
            return True
        yt_id = _extract_yt_id(source.url)
        if yt_id and yt_id in self._cited_yt_ids:
            return True
        return False

    def align_with_reply(self, reply_text: str, query_text: str = "") -> None:
        if not self.entries or not (reply_text or "").strip():
            return

        reply_lower = reply_text.lower()
        reply_compact = _WS_RE.sub("", reply_lower)
        reply_no_de = reply_compact.replace("的", "")

        cited_urls = set(_extract_urls(reply_text))
        cited_yt_ids = {yt for u in cited_urls if (yt := _extract_yt_id(u))}
        cited_articles: set[str] = set()
        for u in cited_urls:
            try:
                art = _onimobile_id(u)
            except ValueError:
                art = ""
            if art:
                cited_articles.add(art)

        known_articles = {
            item.article_id
            for ref in self.entries.values()
            for item in ref.resources
            if item.article_id and item.article_id.isascii() and item.article_id.isdigit()
        }
        for art in known_articles:
            if re.search(rf"(?<!\d){re.escape(art)}(?!\d)", reply_text):
                cited_articles.add(art)

        self._cited_urls = frozenset(cited_urls)
        self._cited_articles = frozenset(cited_articles)
        self._cited_yt_ids = frozenset(cited_yt_ids)

        df: dict[str, int] = {}
        for ref in self.entries.values():
            if ref.kind == "hotfix":
                continue
            for term in ref.match_terms:
                df[term] = df.get(term, 0) + 1

        cite_hits: dict[str, int] = {}
        cited_key_map: dict[str, set[str]] = {}
        term_scores: dict[str, float] = {}
        for uid, ref in self.entries.items():
            if ref.kind == "hotfix":
                cite_hits[uid] = 0
                cited_key_map[uid] = set()
                term_scores[uid] = 0.0
                continue
            c_keys = {
                item.article_id or _extract_yt_id(item.url) or item.url
                for item in ref.resources
                if self.is_cited(item)
            }
            cited_key_map[uid] = c_keys
            cite_hits[uid] = len(c_keys)

            t_score = 0.0
            for term in ref.match_terms:
                if _term_in_reply(term, reply_lower, reply_compact, reply_no_de):
                    freq = df.get(term, 1)
                    weight = 3.0 if freq == 1 else (1.5 if freq == 2 else 0.5)
                    if len(term) >= 3:
                        weight *= 1.15
                    t_score += weight

            title_compact = _WS_RE.sub("", ref.title.lower())
            title_no_de = title_compact.replace("的", "")
            if len(title_compact) >= 3 and (title_compact in reply_compact or title_no_de in reply_no_de):
                t_score += 3.0

            res_title_bonus = 0.0
            generic_res_title = f"{title_compact}相關資料" if title_compact else ""
            for item in ref.resources:
                rt = _WS_RE.sub("", (item.title or "").lower())
                if len(rt) >= 4 and rt != generic_res_title and rt in reply_compact:
                    res_title_bonus += 2.0
                    if res_title_bonus >= 4.0:
                        break
            term_scores[uid] = t_score + res_title_bonus

        primary_ids = [uid for uid, r in self.entries.items() if r.kind not in ("related", "hotfix")]
        related_ids = [uid for uid, r in self.entries.items() if r.kind == "related"]
        has_lookup = any(self.entries[u].kind == "lookup" for u in primary_ids)
        max_lookup_term = max((term_scores[u] for u in primary_ids if self.entries[u].kind == "lookup"), default=0.0)
        best_primary_term = max((term_scores[u] for u in primary_ids), default=0.0)
        best_any_cite = max(cite_hits.values(), default=0)

        selected: list[str] = []
        if best_any_cite > 0 or best_primary_term >= 3.0:
            threshold = max(3.0, best_primary_term * 0.35)
            ordered_primaries = sorted(
                primary_ids,
                key=lambda u: (
                    0 if self.entries[u].kind == "verified" else 1,
                    0 if term_scores[u] >= threshold else 1,
                    0 if cite_hits[u] > 0 else 1,
                    -term_scores[u],
                    -cite_hits[u],
                    -self.entries[u].score,
                    self.entries[u].order,
                ),
            )
            covered_cited_keys: set[str] = set()
            for uid in ordered_primaries:
                ref = self.entries[uid]
                new_cited = cited_key_map[uid] - covered_cited_keys
                if ref.kind == "verified":
                    selected.append(uid)
                    covered_cited_keys.update(cited_key_map[uid])
                    continue
                if term_scores[uid] >= threshold:
                    if (
                        has_lookup
                        and max_lookup_term >= 6.0
                        and ref.kind in ("lore", "slang")
                        and 0.0 < ref.score < 12.0
                        and not new_cited
                    ):
                        continue
                    selected.append(uid)
                    covered_cited_keys.update(cited_key_map[uid])
                elif new_cited:
                    selected.append(uid)
                    covered_cited_keys.update(cited_key_map[uid])

            selected_has_resources = any(self.entries[u].resources for u in selected)
            for uid in related_ids:
                new_cited = cited_key_map[uid] - covered_cited_keys
                if new_cited or (not selected_has_resources and term_scores[uid] >= 4.5):
                    selected.append(uid)
                    covered_cited_keys.update(cited_key_map[uid])
        else:
            verified_ids = [u for u in primary_ids if self.entries[u].kind == "verified"]
            if verified_ids:
                selected.extend(verified_ids)
            elif has_lookup:
                auto_scores = [
                    self.entries[u].score
                    for u in primary_ids
                    if self.entries[u].kind in ("lore", "slang")
                ]
                if not auto_scores or max(auto_scores) < 12.0:
                    selected.extend(u for u in primary_ids if self.entries[u].kind == "lookup")
                else:
                    top_score = max(self.entries[u].score for u in primary_ids)
                    for u in primary_ids:
                        ref = self.entries[u]
                        if ref.kind == "lookup":
                            selected.append(u)
                        elif top_score >= 25.0 and 0.0 < ref.score < top_score * 0.25 and ref.score < 12.0:
                            continue
                        elif ref.kind == "slang" and 0.0 < ref.score < 12.0:
                            continue
                        else:
                            selected.append(u)
            else:
                best_any_term = max(term_scores.values(), default=0.0)
                if best_any_term == 0.0:
                    # Pure speculative auto-RAG with 0 citations and 0 term overlap:
                    # keep self.entries intact for diagnostics, but activate none.
                    self._selected_ids = []
                    self._aligned = True
                    return
                top_score = max((self.entries[u].score for u in primary_ids), default=0.0)
                for u in primary_ids:
                    ref = self.entries[u]
                    if top_score >= 25.0 and 0.0 < ref.score < top_score * 0.25 and ref.score < 12.0:
                        continue
                    if ref.kind == "slang" and top_score >= 12.0 and 0.0 < ref.score < 12.0:
                        continue
                    selected.append(u)

            if not primary_ids or not any(self.entries[u].resources for u in selected):
                selected.extend(related_ids)

        if not selected:
            selected = list(primary_ids) or list(self.entries)

        selected.sort(
            key=lambda u: (
                0 if cite_hits[u] > 0 else 1,
                0 if self.entries[u].kind == "verified" else 1,
                0 if self.entries[u].kind == "lookup" else 1,
                -cite_hits[u],
                -term_scores[u],
                -self.entries[u].score,
                self.entries[u].order,
            )
        )
        self._selected_ids = list(dict.fromkeys(selected))
        self._aligned = True

    @property
    def active_entries(self) -> dict[str, Reference]:
        if self._selected_ids is not None:
            return {uid: self.entries[uid] for uid in self._selected_ids if uid in self.entries}
        ordered = sorted(
            self.entries.items(),
            key=lambda kv: (
                _KIND_PRIORITY.get(kv[1].kind, 0) == 0,
                -_KIND_PRIORITY.get(kv[1].kind, 0),
                -kv[1].score,
                kv[1].order,
            ),
        )
        return dict(ordered)

    @property
    def resources(self) -> list[OnlineSource]:
        active = self.active_entries
        has_primary_resources = any(ref.kind != "related" and ref.resources for ref in active.values())
        unique: dict[str, OnlineSource] = {}

        if self._aligned:
            cited_keys: set[str] = set()
            for ref in active.values():
                for item in ref.resources:
                    if not self.is_cited(item):
                        continue
                    key = item.article_id or item.url
                    cited_keys.add(key)
                    if key not in unique or (not unique[key].url and item.url):
                        unique[key] = item

            soft_cap = max(12, len(cited_keys))
            for ref in active.values():
                if has_primary_resources and ref.kind == "related":
                    continue
                added_for_entry = 0
                for item in ref.resources:
                    key = item.article_id or item.url
                    if key in unique:
                        if not unique[key].url and item.url:
                            unique[key] = item
                        continue
                    if len(unique) >= soft_cap or added_for_entry >= 5:
                        continue
                    unique[key] = item
                    added_for_entry += 1
            return list(unique.values())

        for ref in active.values():
            if has_primary_resources and ref.kind == "related":
                continue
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
        active = self.active_entries
        if any(set(ref.replaces).intersection(active) for ref in active.values()):
            return "🟠 存在版本差異"
        if any(r.kind != "related" and (not r.volatile or r.updated) for r in active.values()):
            return "🟢 直接收錄"
        if active or self.dynamic:
            return "🟡 間接參考或缺少版本基準"
        return "⚪ 尚未收錄"


current_evidence: ContextVar[Evidence | None] = ContextVar("wiki_evidence", default=None)
