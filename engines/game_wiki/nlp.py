"""Korean/Chinese NLP helpers, coordinate detection, and abstention token detectors."""

from __future__ import annotations

import re
from functools import lru_cache

from engines.game_wiki.constants import (
    _COORD_EP_RES,
    _HANGUL_SYLLABLE_ONLY_RE,
    _HANGUL_SYLLABLE_TOKEN_RE,
    _HANGUL_TOKEN_RE,
    _KR_PARTICLES,
    _KR_TRANSLATION_CUES,
    _NON_CJK_RE,
    _QUERY_FILLER_RE,
    _ZH_STOP_PHRASES_WITHOUT_DE_RE,
    _ZH_X_OF_Y_RE,
)
from engines.game_wiki.pack import (
    get_active_wiki_hooks,
    get_active_wiki_pack,
    get_generic_keywords,
)


@lru_cache(maxsize=2048)
def _boundary_pattern(token: str, full_boundary: bool) -> re.Pattern[str]:
    if full_boundary:
        return re.compile(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])")
    return re.compile(rf"(?<![a-z0-9]){re.escape(token)}")


def _token_in_text(token: str, text: str) -> bool:
    """邊界安全的子字串檢查：避免 '2技' 誤命中 'ep2技巧' 或短英文詞誤中單字內部。"""
    if not token or not text:
        return False
    if token.isascii() and token.isalnum() and len(token) <= 3:
        return bool(_boundary_pattern(token, True).search(text))
    if token[0].isascii() and token[0].isalnum():
        return bool(_boundary_pattern(token, False).search(text))
    return token in text


def _strip_query_filler(text: str) -> str:
    """萃取去除口語問句贅字與標點後的核心查詢詞（小寫）。"""
    if not text:
        return ""
    return _QUERY_FILLER_RE.sub(" ", text.lower()).strip()


def _analyze_dynamic_room_patterns(query_text: str) -> tuple[list[str], set[str]]:
    """
    動態語法與結構解析擴充點：
    若目前生效的外部 pack 提供 `pack_hooks.analyze_dynamic_room_patterns`，則委派其解析並回傳 `(notes, boost_kws)`；
    無外部 hooks 時安全回傳 `([], set())`。
    """
    hooks = get_active_wiki_hooks()
    if hooks is not None and hasattr(hooks, "analyze_dynamic_room_patterns"):
        res = hooks.analyze_dynamic_room_patterns(query_text)
        if isinstance(res, tuple) and len(res) == 2:
            return list(res[0]), set(res[1])
    return [], set()


def _detect_query_coordinates(query_text: str) -> dict[str, set[str]]:
    """
    從提問文本萃取三維座標 (series / timelines / chapters)：
    若外部 pack 提供 `pack_hooks.detect_query_coordinates`，則委派執行；
    否則僅以通用章節正則 `_COORD_EP_RES` 萃取 `chapters`，`series` 與 `timelines` 回傳空集合。
    """
    hooks = get_active_wiki_hooks()
    if hooks is not None and hasattr(hooks, "detect_query_coordinates"):
        res = hooks.detect_query_coordinates(query_text)
        if isinstance(res, dict):
            return {
                "series": set(res.get("series") or ()),
                "timelines": set(res.get("timelines") or ()),
                "chapters": set(res.get("chapters") or ()),
            }

    t = (query_text or "").lower()
    chapters: set[str] = set()
    for ep_key, ep_re in _COORD_EP_RES.items():
        if ep_re.search(t):
            chapters.add(ep_key)
    return {"series": set(), "timelines": set(), "chapters": chapters}


def _extract_chinese_subterms(text: str) -> list[str]:
    """
    將連續無空格的中文句子切分為高辨識度的 2~6 字專有詞片段（並自動為「X的Y」補上「XY」無的字別名）。
    """
    if not text:
        return []
    subterms: list[str] = []
    generic_keywords = get_generic_keywords()

    # 1. 先將口語贅詞（但保留「的」以利辨識「X的Y」類複合專有名詞）替換為空格
    pre_cleaned = _NON_CJK_RE.sub(" ", text)
    pre_cleaned = _ZH_STOP_PHRASES_WITHOUT_DE_RE.sub(" ", pre_cleaned)

    # 抓取乾淨的「X的Y」複合專有名詞，同時產生「XY」無「的」字別名
    for m in _ZH_X_OF_Y_RE.finditer(pre_cleaned):
        p1, p2 = m.group(1).strip("的"), m.group(2).strip("的")
        if len(p1) >= 2 and len(p2) >= 2:
            subterms.extend([f"{p1}的{p2}", f"{p1}{p2}", p1, p2])

    # 2. 再將「的」也作為分隔符切開，提取所有 2~6 字的核心名詞/觀念詞
    for seg in pre_cleaned.split("的"):
        for part in seg.split():
            part = part.strip()
            if not part or part.lower() in generic_keywords:
                continue
            if 2 <= len(part) <= 6:
                subterms.append(part)
                if len(part) >= 4:
                    subterms.append(part[:2])
                    subterms.append(part[-2:])
            elif len(part) > 6:
                for i in range(0, len(part) - 2):
                    subterms.append(part[i : i + 3])

    dedup: list[str] = []
    seen: set[str] = set()
    for s in subterms:
        sl = s.lower()
        if sl not in seen and sl not in generic_keywords and len(sl) >= 2:
            seen.add(sl)
            dedup.append(s)
    return dedup


def _strip_korean_particles(token: str) -> str:
    """
    僅對純韓文音節詞彙 (가-힣) 剝除常見後接助詞／繫詞尾碼；
    若含初聲／相容字母 (ㄱ-ㅎ/ㅏ-ㅣ) 或剩餘詞幹不足 2 字則原樣安全回傳。
    """
    if not token:
        return ""
    if not _HANGUL_SYLLABLE_ONLY_RE.fullmatch(token):
        return token
    for suffix in _KR_PARTICLES:
        if token.endswith(suffix):
            stem = token[: -len(suffix)]
            if len(stem) >= 2 and _HANGUL_SYLLABLE_ONLY_RE.fullmatch(stem):
                return stem
    return token


_strip_korean_particle = _strip_korean_particles


def _build_covered_corpus(
    slang_hits: list[dict],
    lore_hits: list[dict],
    related_hits: list[dict],
) -> str:
    return " ".join(
        e["body"] + " " + " ".join(e.get("keywords", []))
        for e in (slang_hits + lore_hits + related_hits)
    ).lower()


def _detect_unmatched_korean_tokens(
    query_text: str,
    slang_hits: list[dict],
    lore_hits: list[dict],
    related_hits: list[dict],
) -> list[str]:
    """
    找出輸入文字或 OCR 中出現、但未命中任何本地知識庫條目的韓文詞塊，
    用於注入「防錨定腦補警告 (Anti-Anchoring Guard)」，防止小模型把未知韓文硬湊進旁邊的已知詞彙。
    """
    hooks = get_active_wiki_hooks()
    if hooks is not None and hasattr(hooks, "detect_unmatched_korean_tokens"):
        return list(hooks.detect_unmatched_korean_tokens(query_text, slang_hits, lore_hits, related_hits))

    kr_tokens = _HANGUL_TOKEN_RE.findall(query_text)
    if not kr_tokens:
        return []

    pack = get_active_wiki_pack()
    common_kr_stopwords = {str(s).strip().lower() for s in pack.get("common_kr_stopwords", []) if str(s).strip()}
    covered_corpus = _build_covered_corpus(slang_hits, lore_hits, related_hits)
    unmatched: list[str] = []
    for tok in dict.fromkeys(kr_tokens):
        tok_l = tok.lower()
        stem_l = _strip_korean_particles(tok_l)
        if tok_l in common_kr_stopwords or (stem_l and stem_l in common_kr_stopwords):
            continue
        if hooks is not None and hasattr(hooks, "is_ignored_korean_token") and hooks.is_ignored_korean_token(tok_l):
            continue
        is_covered = (
            tok_l in covered_corpus
            or (bool(stem_l) and stem_l != tok_l and stem_l in covered_corpus)
        )
        if not is_covered:
            unmatched.append(tok)
    return unmatched


def _detect_unmatched_chinese_tokens(
    query_text: str,
    slang_hits: list[dict],
    lore_hits: list[dict],
    related_hits: list[dict],
) -> list[str]:
    """
    偵測提問中明確點名詢問、卻不在檢索結果中的領域特定中文詞彙（委派外部 pack_hooks 處理；無 hooks 時回傳空清單）。
    """
    hooks = get_active_wiki_hooks()
    if hooks is not None and hasattr(hooks, "detect_unmatched_chinese_tokens"):
        return list(hooks.detect_unmatched_chinese_tokens(query_text, slang_hits, lore_hits, related_hits))
    return []


_extract_unmatched_specific_zh_en_terms = _detect_unmatched_chinese_tokens


def _is_korean_translation_request(query_text: str, ocr_extracted_text: str = "") -> bool:
    """
    判斷是否為「韓文攻略短句／截圖翻譯請求」：
    1. 提問或 OCR 文字必須至少包含韓文音節詞塊 (가-힣, 長度>=2)；純初聲縮寫不觸發翻譯模式。
    2. 提問出現翻譯／意思關鍵詞，或包含 >= 3 個空白分隔之韓文音節詞塊時，啟動翻譯輔助模式。
    """
    q_text = query_text or ""
    combined = f"{q_text}\n{ocr_extracted_text or ''}"
    if not _HANGUL_SYLLABLE_TOKEN_RE.search(combined):
        return False
    q_lower = q_text.lower()
    if any(cue in q_lower for cue in _KR_TRANSLATION_CUES):
        return True
    if len(_HANGUL_SYLLABLE_TOKEN_RE.findall(q_text)) >= 3:
        return True
    return False
