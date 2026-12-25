"""Deterministic Modified Hepburn kana-to-Romaji converter (pure stdlib).

Zero LLM calls and strict input validation: returns ``""`` when input is empty,
contains no kana, or contains kanji / unsupported scripts so callers never emit
broken half-converted readings.
"""

from __future__ import annotations

_KATA_START = 0x30A1  # ァ
_KATA_END = 0x30F6    # ヶ
_KATA_TO_HIRA_OFFSET = 0x60

_SPECIAL_KATA_MAP: dict[str, str] = {
    "\u30f7": "ゔぁ",  # ヷ
    "\u30f8": "ゔぃ",  # ヸ
    "\u30f9": "ゔぇ",  # ヹ
    "\u30fa": "ゔぉ",  # ヺ
}

_DIGRAPH_MAP: dict[str, str] = {
    # Standard youon
    "きゃ": "kya", "きゅ": "kyu", "きょ": "kyo",
    "しゃ": "sha", "しゅ": "shu", "しょ": "sho",
    "ちゃ": "cha", "ちゅ": "chu", "ちょ": "cho",
    "にゃ": "nya", "にゅ": "nyu", "にょ": "nyo",
    "ひゃ": "hya", "ひゅ": "hyu", "ひょ": "hyo",
    "みゃ": "mya", "みゅ": "myu", "みょ": "myo",
    "りゃ": "rya", "りゅ": "ryu", "りょ": "ryo",
    "ぎゃ": "gya", "ぎゅ": "gyu", "ぎょ": "gyo",
    "じゃ": "ja", "じゅ": "ju", "じょ": "jo",
    "ぢゃ": "ja", "ぢゅ": "ju", "ぢょ": "jo",
    "びゃ": "bya", "びゅ": "byu", "びょ": "byo",
    "ぴゃ": "pya", "ぴゅ": "pyu", "ぴょ": "pyo",
    # Common loanword extensions
    "ふぁ": "fa", "ふぃ": "fi", "ふぇ": "fe", "ふぉ": "fo", "ふゅ": "fyu",
    "てぃ": "ti", "てゅ": "tyu",
    "でぃ": "di", "でゅ": "dyu",
    "とぅ": "tu", "どぅ": "du",
    "うぃ": "wi", "うぇ": "we", "うぉ": "wo",
    "しぇ": "she", "じぇ": "je", "ちぇ": "che",
    "つぁ": "tsa", "つぃ": "tsi", "つぇ": "tse", "つぉ": "tso",
    "ゔぁ": "va", "ゔぃ": "vi", "ゔぇ": "ve", "ゔぉ": "vo", "ゔゅ": "vyu",
    "いぇ": "ye",
    "くぁ": "kwa", "くぃ": "kwi", "くぇ": "kwe", "くぉ": "kwo",
    "ぐぁ": "gwa",
}

_SINGLE_MAP: dict[str, str] = {
    # Seion
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o",
    "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so",
    "た": "ta", "ち": "chi", "つ": "tsu", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo",
    "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro",
    "わ": "wa", "ゐ": "wi", "ゑ": "we", "を": "o",
    # Dakuon
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go",
    "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "ji", "づ": "zu", "で": "de", "ど": "do",
    "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ゔ": "vu",
    # Handakuon
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po",
    # Standalone small kana fallback
    "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o",
    "ゃ": "ya", "ゅ": "yu", "ょ": "yo", "ゎ": "wa",
    "ゕ": "ka", "ゖ": "ke",
}

_ALLOWED_PUNCT = frozenset("・〜～－-、。！？()（）[]「」/ 　")
_VOWELS = frozenset("aeiou")
_MACRON_MAP: dict[str, str] = {
    "a": "ā",
    "i": "ī",
    "u": "ū",
    "e": "ē",
    "o": "ō",
}


def _katakana_to_hiragana(text: str) -> str:
    chars: list[str] = []
    for ch in text:
        if ch in _SPECIAL_KATA_MAP:
            chars.append(_SPECIAL_KATA_MAP[ch])
        else:
            code = ord(ch)
            if _KATA_START <= code <= _KATA_END:
                chars.append(chr(code - _KATA_TO_HIRA_OFFSET))
            else:
                chars.append(ch)
    return "".join(chars)


def kana_to_romaji(text: str) -> str:
    """Convert a kana-only reading string to Modified Hepburn Romaji.

    Returns ``""`` if ``text`` is empty, has no kana, or contains any kanji or
    unsupported characters outside kana, ASCII digits, and common punctuation.
    """
    if not text or not isinstance(text, str):
        return ""

    normalized = _katakana_to_hiragana(text.strip())
    if not normalized:
        return ""

    tokens: list[tuple[str, str]] = []
    has_kana = False
    i = 0
    length = len(normalized)

    while i < length:
        ch = normalized[i]
        if i + 1 < length:
            pair = normalized[i : i + 2]
            if pair in _DIGRAPH_MAP:
                tokens.append(("kana", _DIGRAPH_MAP[pair]))
                has_kana = True
                i += 2
                continue

        if ch == "っ":
            tokens.append(("sokuon", ""))
            has_kana = True
        elif ch == "ん":
            tokens.append(("n", ""))
            has_kana = True
        elif ch == "ー":
            tokens.append(("long", ""))
        elif ch in _SINGLE_MAP:
            tokens.append(("kana", _SINGLE_MAP[ch]))
            has_kana = True
        elif ch.isascii() and ch.isdigit() or ch in _ALLOWED_PUNCT:
            tokens.append(("punct", ch))
        else:
            return ""
        i += 1

    if not has_kana:
        return ""

    out: list[str] = []
    total = len(tokens)
    for idx, (kind, val) in enumerate(tokens):
        if kind == "kana":
            out.append(val)
        elif kind == "punct":
            out.append(val)
        elif kind == "sokuon":
            if idx + 1 < total and tokens[idx + 1][0] == "kana":
                nxt = tokens[idx + 1][1]
                if nxt and nxt[0] not in _VOWELS:
                    out.append("t" if nxt.startswith("ch") else nxt[0])
        elif kind == "n":
            if idx + 1 < total and tokens[idx + 1][0] == "kana":
                nxt = tokens[idx + 1][1]
                if nxt and (nxt[0] in _VOWELS or nxt[0] == "y"):
                    out.append("n'")
                else:
                    out.append("n")
            else:
                out.append("n")
        elif kind == "long":
            if out and out[-1]:
                last_char = out[-1][-1]
                if last_char in _MACRON_MAP:
                    out[-1] = out[-1][:-1] + _MACRON_MAP[last_char]

    return "".join(out).strip()


def format_reading_with_romaji(reading: str) -> str:
    """Return ``reading `romaji``` when Romaji conversion succeeds, else ``reading``."""
    clean = (reading or "").strip()
    if not clean:
        return ""
    romaji = kana_to_romaji(clean)
    return f"{clean} `{romaji}`" if romaji else clean
