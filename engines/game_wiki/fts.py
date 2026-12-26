"""In-memory SQLite FTS5 / BM25 hybrid retrieval index for game_wiki."""

from __future__ import annotations

import re
import sqlite3
import threading
from typing import Any, Optional

from engines.game_wiki.constants import (
    _DELIM_SPLIT_RE,
    _SHORT_QUALIFIER_STOP_CHARS,
    _ZH_STOP_PHRASES_WITHOUT_DE_RE,
    logger,
)
from engines.game_wiki.nlp import _strip_korean_particles, _strip_query_filler

_FTS_LOCK = threading.RLock()
_FTS_STATE: dict[str, Any] = {
    "conn": None,
    "entries_obj_id": 0,
    "version": -1,
    "doc_count": 0,
}

# Script-boundary strict tokenization: never fuse ASCII/digits with CJK/Hangul.
_SCRIPT_RUN_RE = re.compile(
    r"[a-z0-9]+|[\u4e00-\u9fff]+|[\uac00-\ud7a3]+|[\u3131-\u3163]+"
)
_CLOCK_TIME_RE = re.compile(r"(?<![a-z0-9])\d{1,2}:\d{2}(?::\d{2})?(?![a-z0-9])")
_ATTRIBUTION_CREDIT_RE = re.compile(r"[（(]\s*(?:整理|翻譯|編輯|來源整理)\s*[：:][^）)]*[）)]")


def _fts_quote(token: str) -> str:
    """Quote a token safely for FTS5 MATCH expressions."""
    return '"' + token.replace('"', '""') + '"'


def tokenize_for_fts(
    text: str,
    *,
    strip_zh_stop: bool = False,
    is_query: bool = False,
) -> list[str]:
    """
    Tokenize mixed ASCII / CJK / Hangul text strictly along script boundaries.
    Never fuses ASCII/digits with CJK/Hangul (e.g. 'ep2技巧' -> ['ep2', '技巧']).
    """
    if not text:
        return []

    tokens: list[str] = []
    for match in _SCRIPT_RUN_RE.finditer(text.lower()):
        run = match.group(0)
        first_ch = run[0]

        if first_ch.isascii():
            if len(run) >= 2 or run.isdigit():
                tokens.append(run)
            continue

        if "\u4e00" <= first_ch <= "\u9fff":
            if strip_zh_stop:
                cleaned = _ZH_STOP_PHRASES_WITHOUT_DE_RE.sub(" ", run)
                sub_runs = [s for seg in cleaned.split("的") for s in seg.split() if s]
            else:
                sub_runs = [run]

            for sub in sub_runs:
                if len(sub) >= 2:
                    for i in range(len(sub) - 1):
                        tokens.append(sub[i : i + 2])
                elif (
                    len(sub) == 1
                    and not is_query
                    and sub not in _SHORT_QUALIFIER_STOP_CHARS
                ):
                    tokens.append(sub)
            continue

        if "\uac00" <= first_ch <= "\ud7a3":
            tokens.append(run)
            stem = _strip_korean_particles(run)
            if stem != run and len(stem) >= 2:
                tokens.append(stem)
            if len(stem) >= 3:
                for i in range(len(stem) - 1):
                    tokens.append(stem[i : i + 2])
            continue

        # Hangul jamo run ([\u3131-\u3163]+)
        tokens.append(run)

    return tokens


def _extract_meaningful_units(
    text: str,
    noise_set: set[str],
) -> list[list[str]]:
    """Extract AND-coupled FTS5 units from cleaned query text."""
    core_query = _strip_query_filler(_CLOCK_TIME_RE.sub(" ", text.lower()))
    if not core_query:
        return []

    units: list[list[str]] = []
    seen_units: set[tuple[str, ...]] = set()

    def _push_unit(toks: list[str]) -> None:
        dedup = list(dict.fromkeys(toks))
        if not dedup:
            return
        if len(dedup) == 1 and dedup[0] in noise_set:
            return
        key = tuple(dedup)
        if key not in seen_units:
            seen_units.add(key)
            units.append(dedup)

    for raw_chunk in _DELIM_SPLIT_RE.split(core_query):
        chunk = raw_chunk.strip()
        if not chunk or chunk in noise_set:
            continue

        for match in _SCRIPT_RUN_RE.finditer(chunk):
            run = match.group(0)
            first_ch = run[0]

            if first_ch.isascii():
                if run in noise_set:
                    continue
                if len(run) >= 2 or run.isdigit():
                    _push_unit([run])
                continue

            if "\u4e00" <= first_ch <= "\u9fff":
                if run in noise_set:
                    continue
                cleaned = _ZH_STOP_PHRASES_WITHOUT_DE_RE.sub(" ", run)
                for seg in cleaned.split("的"):
                    for sub in seg.split():
                        if len(sub) < 2 or sub in noise_set:
                            continue
                        sub_toks = tokenize_for_fts(sub, strip_zh_stop=False, is_query=True)
                        _push_unit(sub_toks)
                continue

            if "\uac00" <= first_ch <= "\ud7a3":
                stem = _strip_korean_particles(run)
                if run in noise_set or stem in noise_set or len(stem) < 2:
                    continue
                h_toks = tokenize_for_fts(stem, strip_zh_stop=False, is_query=True)
                _push_unit(h_toks)
                continue

            # Hangul jamo run
            if run not in noise_set and len(run) >= 2:
                _push_unit([run])

    return units


def build_query_fts_units(
    query_text: str,
    generic_keywords: set[str] | frozenset[str] = frozenset(),
    modifier_tokens: set[str] | frozenset[str] = frozenset(),
    query_synonyms_lower: Optional[dict[str, tuple[str, ...]]] = None,
) -> list[list[str]]:
    """
    Build precision-preserving FTS5 query units from a user query.
    Each meaningful word or CJK span becomes one AND-coupled unit so partial-bigram
    typos (e.g. '炎籠魔王' vs '炎龍魔王') cannot leak through.
    """
    if not query_text or not query_text.strip():
        return []

    noise_set = {
        str(tok).strip().lower()
        for tok in (*generic_keywords, *modifier_tokens)
        if str(tok).strip()
    }
    units = _extract_meaningful_units(query_text, noise_set)
    if not units or not query_synonyms_lower:
        return units

    # Inspect query_synonyms_lower so generic/stopword mappings never pollute units;
    # keep returned units tightly focused on the query's own meaningful spans.
    filtered_units: list[list[str]] = []
    for unit in units:
        if len(unit) == 1 and unit[0] in noise_set:
            continue
        filtered_units.append(unit)
    return filtered_units


def _collect_synonym_boost_tokens(
    query_text: str,
    units: list[list[str]],
    noise_set: set[str],
    query_synonyms_lower: Optional[dict[str, tuple[str, ...]]],
) -> list[str]:
    """Collect clean, non-generic synonym tokens for boost-only OR ranking."""
    if not query_synonyms_lower:
        return []

    core_query = _strip_query_filler(query_text.lower())
    candidate_keys: list[str] = []
    for chunk in _DELIM_SPLIT_RE.split(core_query):
        c = chunk.strip()
        if c and c not in noise_set:
            candidate_keys.append(c)
    for unit in units:
        if len(unit) == 1:
            candidate_keys.append(unit[0])

    boost_tokens: list[str] = []
    seen: set[str] = set()
    for key in dict.fromkeys(candidate_keys):
        for syn in query_synonyms_lower.get(key, ()):
            syn_clean = str(syn).strip().lower()
            if not syn_clean or syn_clean in noise_set:
                continue
            for syn_unit in _extract_meaningful_units(syn_clean, noise_set):
                for tok in syn_unit:
                    if tok not in seen and tok not in noise_set:
                        seen.add(tok)
                        boost_tokens.append(tok)
    return boost_tokens


def invalidate_fts_index() -> None:
    """Invalidate and close the in-memory FTS5 SQLite index."""
    with _FTS_LOCK:
        old_conn = _FTS_STATE.get("conn")
        _FTS_STATE["conn"] = None
        _FTS_STATE["entries_obj_id"] = 0
        _FTS_STATE["version"] = -1
        _FTS_STATE["doc_count"] = 0
        if old_conn is not None:
            try:
                old_conn.close()
            except Exception:
                pass


def get_or_build_fts_index(entries: list[dict], version: int) -> sqlite3.Connection:
    """
    Lazily build or reuse an in-memory SQLite FTS5 index keyed by (id(entries), version).
    Indexes only active entries (not e.get('superseded_by')).
    """
    with _FTS_LOCK:
        entries_obj_id = id(entries)
        if (
            _FTS_STATE["conn"] is not None
            and _FTS_STATE["entries_obj_id"] == entries_obj_id
            and _FTS_STATE["version"] == version
        ):
            return _FTS_STATE["conn"]

        old_conn = _FTS_STATE.get("conn")
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.execute(
            "CREATE VIRTUAL TABLE wiki_fts USING fts5("
            "entry_id UNINDEXED, title, keywords, body, "
            "tokenize='unicode61 remove_diacritics 0'"
            ")"
        )

        rows: list[tuple[str, str, str, str]] = []
        for entry in entries:
            if entry.get("superseded_by"):
                continue
            entry_id = str(entry.get("id") or "").strip()
            if not entry_id:
                continue

            title_parts = [
                _ATTRIBUTION_CREDIT_RE.sub("", str(entry.get(k) or "")).strip()
                for k in ("name_zh", "name_kr", "name_tw", "name_kr_cn", "subject", "title")
                if entry.get(k)
            ]
            title_toks: list[str] = []
            for part in title_parts:
                if part:
                    title_toks.extend(tokenize_for_fts(part, strip_zh_stop=False, is_query=False))

            kw_parts = [str(k).strip() for k in (entry.get("keywords") or []) if str(k).strip()]
            kw_parts.extend(str(a).strip() for a in (entry.get("aspects") or []) if str(a).strip())
            kw_toks: list[str] = []
            for kw in kw_parts:
                kw_toks.extend(tokenize_for_fts(kw, strip_zh_stop=False, is_query=False))

            body_toks = tokenize_for_fts(
                _ATTRIBUTION_CREDIT_RE.sub("", str(entry.get("body") or "")),
                strip_zh_stop=False,
                is_query=False,
            )
            rows.append((
                entry_id,
                " ".join(title_toks),
                " ".join(kw_toks),
                " ".join(body_toks),
            ))

        if rows:
            conn.executemany(
                "INSERT INTO wiki_fts (entry_id, title, keywords, body) VALUES (?, ?, ?, ?)",
                rows,
            )
            conn.commit()

        _FTS_STATE["conn"] = conn
        _FTS_STATE["entries_obj_id"] = entries_obj_id
        _FTS_STATE["version"] = version
        _FTS_STATE["doc_count"] = len(rows)

        if old_conn is not None and old_conn is not conn:
            try:
                old_conn.close()
            except Exception:
                pass

        return conn


def query_fts_scores(
    entries: list[dict],
    version: int,
    query_text: str,
    *,
    generic_keywords: Optional[set[str] | frozenset[str]] = None,
    modifier_tokens: Optional[set[str] | frozenset[str]] = None,
    query_synonyms_lower: Optional[dict[str, tuple[str, ...]]] = None,
    limit: int = 30,
) -> dict[str, dict]:
    """
    Query the in-memory FTS5 index with BM25 weighting (title=3.0, keywords=2.5, body=1.0).
    Returns a mapping of entry_id -> {
        'bm25_norm': float,
        'rescue_eligible': bool,
        'all_units_matched': bool,
        'matched_units': int,
        'total_units': int,
    }.
    """
    if not entries or not query_text or not query_text.strip() or limit <= 0:
        return {}

    gen_kws = generic_keywords or frozenset()
    mod_toks = modifier_tokens or frozenset()
    syns_lower = query_synonyms_lower or {}
    noise_set = {
        str(tok).strip().lower()
        for tok in (*gen_kws, *mod_toks)
        if str(tok).strip()
    }

    units = build_query_fts_units(query_text, gen_kws, mod_toks, syns_lower)
    if not units:
        return {}

    total_units = len(units)
    results: dict[str, dict] = {}
    matched_unit_counts: dict[str, int] = {}
    matched_unit_raw_sums: dict[str, float] = {}

    with _FTS_LOCK:
        conn = get_or_build_fts_index(entries, version)
        if _FTS_STATE["doc_count"] == 0:
            return {}

        sql = (
            "SELECT entry_id, bm25(wiki_fts, 0.0, 3.0, 2.5, 1.0) AS score "
            "FROM wiki_fts WHERE wiki_fts MATCH ? ORDER BY score ASC LIMIT ?"
        )

        # 1. Strict AND across all units (rescue_eligible=True, all_units_matched=True)
        all_tokens_flat = [tok for u in units for tok in u]
        strict_and_expr = " AND ".join(_fts_quote(tok) for tok in all_tokens_flat)
        try:
            for eid, bm25_val in conn.execute(sql, (strict_and_expr, limit)):
                raw = max(0.0, -float(bm25_val))
                bm25_norm = raw / (raw + 3.0)
                results[eid] = {
                    "bm25_norm": bm25_norm,
                    "rescue_eligible": True,
                    "all_units_matched": True,
                    "matched_units": total_units,
                    "total_units": total_units,
                }
        except sqlite3.OperationalError as exc:
            logger.debug(f"FTS5 strict AND query skipped: {exc}")

        # 2. Multi-unit coverage (len(units) >= 2): matched_units >= 2 and coverage >= 0.65
        if total_units >= 2:
            per_unit_limit = max(limit * 2, 60)
            for unit in units:
                unit_expr = " AND ".join(_fts_quote(tok) for tok in unit)
                try:
                    for eid, bm25_val in conn.execute(sql, (unit_expr, per_unit_limit)):
                        raw = max(0.0, -float(bm25_val))
                        matched_unit_counts[eid] = matched_unit_counts.get(eid, 0) + 1
                        matched_unit_raw_sums[eid] = matched_unit_raw_sums.get(eid, 0.0) + raw
                except sqlite3.OperationalError as exc:
                    logger.debug(f"FTS5 unit query skipped: {exc}")

            for eid, m_count in matched_unit_counts.items():
                if eid in results:
                    continue
                if m_count >= 2 and (m_count / total_units) >= 0.65:
                    raw_sum = matched_unit_raw_sums.get(eid, 0.0)
                    bm25_norm = raw_sum / (raw_sum + 3.0)
                    results[eid] = {
                        "bm25_norm": bm25_norm,
                        "rescue_eligible": True,
                        "all_units_matched": m_count == total_units,
                        "matched_units": m_count,
                        "total_units": total_units,
                    }

        # 3. Boost-only OR scores (rescue_eligible=False) for lexical rank refinement
        or_tokens = list(dict.fromkeys(all_tokens_flat))
        for syn_tok in _collect_synonym_boost_tokens(query_text, units, noise_set, syns_lower):
            if syn_tok not in or_tokens:
                or_tokens.append(syn_tok)

        if or_tokens:
            or_expr = " OR ".join(_fts_quote(tok) for tok in or_tokens)
            try:
                for eid, bm25_val in conn.execute(sql, (or_expr, max(limit, 50))):
                    raw = max(0.0, -float(bm25_val))
                    bm25_norm = raw / (raw + 3.0)
                    if eid in results:
                        if bm25_norm > results[eid]["bm25_norm"]:
                            results[eid]["bm25_norm"] = bm25_norm
                    else:
                        results[eid] = {
                            "bm25_norm": bm25_norm,
                            "rescue_eligible": False,
                            "all_units_matched": False,
                            "matched_units": matched_unit_counts.get(eid, 0),
                            "total_units": total_units,
                        }
            except sqlite3.OperationalError as exc:
                logger.debug(f"FTS5 OR boost query skipped: {exc}")

    return results
