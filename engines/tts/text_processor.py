"""Text sanitization, duration-weighted truncation, and sentence chunking for TTS."""

from __future__ import annotations

import re
from typing import Optional

try:
    import emoji as _emoji_lib  # type: ignore
except ImportError:
    _emoji_lib = None

_UNICODE_EMOJI_RE = re.compile(
    r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\uFE0F\u200D]"
)
_SPEECH_CJK_CHAR_RE = re.compile(r"[\u3040-\u30FF\u3100-\u312F\u4E00-\u9FFF\uAC00-\uD7AF]")
_SPEECH_LATIN_CHAR_RE = re.compile(r"[A-Za-z]")
_JAPANESE_KANA_RE = re.compile(r"[\u3040-\u30FF]")
_CJK_HAN_RE = re.compile(r"[\u4E00-\u9FFF]")
_ZH_DIGITS = "零一二三四五六七八九"
_FULLWIDTH_DIGITS_TRANS = str.maketrans("０１２３４５６７８９", "0123456789")
_F5_TERMINAL_PUNCT_RE = re.compile(r"[。！？!?.,;；…]$")
_F5_CHINESE_UNIT_LOOKAHEAD = (
    r"(?:點鐘|點|個|次|場|天|分鐘|分|小時|張|隻|本|瓶|杯|塊|元|歲|年|月|週|周|遍|回|把|局|條|位|名|種|套|件|台|支|顆|雙|對)"
)


def contains_japanese_kana(text: str) -> bool:
    """Return True when text contains Japanese Hiragana or Katakana characters."""
    return bool(_JAPANESE_KANA_RE.search(text or ""))


def _section_to_zh(val: int, *, allow_omit_one_ten: bool) -> str:
    if val <= 0 or val >= 10000:
        return ""
    units = ((1000, "千"), (100, "百"), (10, "十"), (1, ""))
    out: list[str] = []
    need_zero = False
    for div, unit in units:
        d = (val // div) % 10
        if d == 0:
            if out:
                need_zero = True
            continue
        if need_zero:
            out.append("零")
            need_zero = False
        if unit == "十" and d == 1 and allow_omit_one_ten and not out:
            out.append("十")
        else:
            out.append(_ZH_DIGITS[d] + unit)
    return "".join(out)


def _digits_to_zh(digits: str) -> str:
    return "".join(_ZH_DIGITS[int(ch)] if "0" <= ch <= "9" else ch for ch in digits)


def int_to_chinese_cardinal(n: int) -> str:
    """Convert an integer to spoken Chinese cardinal numerals (0..999_999_999 + digit fallback)."""
    num = int(n)
    if num == 0:
        return "零"
    if num < 0:
        return "負" + int_to_chinese_cardinal(-num)
    if num > 999_999_999:
        return _digits_to_zh(str(num))

    yi = num // 100_000_000
    wan = (num % 100_000_000) // 10_000
    rem = num % 10_000
    parts: list[str] = []
    if yi > 0:
        parts.append(_section_to_zh(yi, allow_omit_one_ten=True) + "億")
    if wan > 0:
        if yi > 0 and wan < 1000:
            parts.append("零")
        parts.append(_section_to_zh(wan, allow_omit_one_ten=(yi == 0)) + "萬")
    if rem > 0:
        if (yi > 0 or wan > 0) and rem < 1000:
            parts.append("零")
        parts.append(_section_to_zh(rem, allow_omit_one_ten=(yi == 0 and wan == 0)))
    return "".join(parts)


def _decimal_str_to_zh(num_str: str) -> str:
    if "." in num_str:
        int_part, frac_part = num_str.split(".", 1)
        neg = int_part.startswith("-")
        abs_int = int_part[1:] if neg else int_part
        prefix = "負" if neg else ""
        return f"{prefix}{int_to_chinese_cardinal(int(abs_int))}點{_digits_to_zh(frac_part)}"
    neg = num_str.startswith("-")
    abs_int = num_str[1:] if neg else num_str
    prefix = "負" if neg else ""
    return f"{prefix}{int_to_chinese_cardinal(int(abs_int))}"


def normalize_chinese_numbers_for_f5(text: str) -> str:
    """Normalize Arabic numerals in Chinese text into spoken Hanzi for F5-TTS without touching ASCII codes."""
    s = str(text or "")
    if not s or not _CJK_HAN_RE.search(s) or is_latin_dominant(s):
        return s

    s = s.translate(_FULLWIDTH_DIGITS_TRANS)

    # 1. Percentages: e.g. 50%, -3.5% -> 百分之五十, 百分之負三點五
    s = re.sub(
        r"(?<![A-Za-z\d])(-?\d+(?:\.\d+)?)%(?![A-Za-z])",
        lambda m: "百分之" + _decimal_str_to_zh(m.group(1)),
        s,
    )

    # 2. Clock times: e.g. 2:00 -> 兩點整, 8:30 -> 八點半, 8:05 -> 八點零五分
    def _repl_time(m: re.Match[str]) -> str:
        hour = int(m.group(1))
        minute = int(m.group(2))
        if not (0 <= hour <= 23):
            return m.group(0)
        h_zh = "兩" if hour == 2 else int_to_chinese_cardinal(hour)
        if minute == 0:
            return f"{h_zh}點整"
        if minute == 30:
            return f"{h_zh}點半"
        if 1 <= minute <= 9:
            return f"{h_zh}點零{_digits_to_zh(str(minute))}分"
        return f"{h_zh}點{int_to_chinese_cardinal(minute)}分"

    s = re.sub(
        r"(?<![A-Za-z\d])(\d{1,2}):([0-5]\d)(?![A-Za-z\d])(?!:\d)",
        _repl_time,
        s,
    )

    # 3. Years: e.g. 2026年 -> 二零二六年
    s = re.sub(
        r"(?<![A-Za-z\d])(\d{4})年",
        lambda m: _digits_to_zh(m.group(1)) + "年",
        s,
    )

    # 4. Negative / Decimal numbers: e.g. 3.14 -> 三點一四 (skip v2.3, 1.2.3)
    s = re.sub(
        r"(?<![A-Za-z\d.])(-?\d+)\.(\d+)(?![A-Za-z\d.])",
        lambda m: _decimal_str_to_zh(f"{m.group(1)}.{m.group(2)}"),
        s,
    )

    # 5. Long digit codes (6+) or leading-zero / room-floor-ID codes: digit-by-digit
    s = re.sub(
        r"(?<![A-Za-z\d])(?:0\d+(?![A-Za-z\d])|\d{6,}(?![A-Za-z\d])|\d{3,}(?=[號樓房室層組區]))",
        lambda m: _digits_to_zh(m.group(0)),
        s,
    )

    # 6. Standalone '2' before common Chinese measure words -> 兩 (strip optional space)
    s = re.sub(
        rf"(?<![A-Za-z\d])2\s*(?={_F5_CHINESE_UNIT_LOOKAHEAD})",
        "兩",
        s,
    )

    # 7. Remaining standalone integers (skip ASCII-attached like EP2, S1, v2.3, 1.2.3, GPT-4)
    s = re.sub(
        r"(?<![A-Za-z\d])(?<![A-Za-z]-)(?<![A-Za-z0-9]\.)-?\d+(?![A-Za-z\d])(?!(?:\.[A-Za-z0-9]))",
        lambda m: int_to_chinese_cardinal(int(m.group(0))),
        s,
    )
    return s


def prepare_text_for_f5(text: str) -> str:
    """Normalize numerals and ensure sentence-ending punctuation for stable F5-TTS synthesis."""
    s = normalize_chinese_numbers_for_f5(text)
    s = re.sub(r"\s+", " ", s).strip().rstrip("，,、 ")
    if not s:
        return ""
    if not _F5_TERMINAL_PUNCT_RE.search(s):
        if _SPEECH_CJK_CHAR_RE.search(s):
            s += "。"
        elif _SPEECH_LATIN_CHAR_RE.search(s) or re.search(r"\d", s):
            s += "."
        else:
            s += "。"
    return s


def is_latin_dominant(text: str) -> bool:
    """Return True when text is predominantly English/Latin rather than CJK."""
    s = str(text or "")
    latin_cnt = len(_SPEECH_LATIN_CHAR_RE.findall(s))
    cjk_cnt = len(_SPEECH_CJK_CHAR_RE.findall(s))
    return latin_cnt >= 12 and latin_cnt > cjk_cnt * 2


def _char_speech_units(ch: str) -> float:
    return 1.0 if _SPEECH_CJK_CHAR_RE.match(ch) else 0.22


def truncate_for_tts(text: str, max_units: int) -> str:
    """Truncate text using duration-weighted speech units (1.0 CJK, 0.22 ASCII) on clean boundaries."""
    s = (text or "").strip()
    if not s:
        return ""
    limit = max(10, int(max_units))
    units = 0.0
    cut_idx: Optional[int] = None
    for i, ch in enumerate(s):
        units += _char_speech_units(ch)
        if units > limit + 1e-9:
            cut_idx = i
            break
    if cut_idx is None:
        return s.rstrip("，,、 ")

    prefix = s[:cut_idx]
    min_sent_idx = int(len(prefix) * 0.70)
    best_sent = -1
    for m in re.finditer(r"[。！？!?]|(?:\.(?=\s|$))", prefix):
        if m.end() >= min_sent_idx:
            best_sent = m.end()
    if best_sent > 0:
        return prefix[:best_sent].strip().rstrip("，,、 ")

    if cut_idx < len(s) and re.match(r"[A-Za-z0-9']", prefix[-1:] or "") and re.match(r"[A-Za-z0-9']", s[cut_idx]):
        last_ws = max(prefix.rfind(" "), prefix.rfind("\t"), prefix.rfind("\n"))
        if last_ws > 0:
            prefix = prefix[:last_ws]

    return prefix.strip().rstrip("，,、 ")


def _split_oversized_piece(piece: str, limit: int) -> list[str]:
    """Split an oversized clause cleanly without cutting English words in the middle."""
    rem = (piece or "").strip()
    if not rem:
        return []
    out: list[str] = []
    while len(rem) > limit:
        window = rem[: limit + 1]
        ws = max(window.rfind(" "), window.rfind("\t"))
        if ws >= limit // 3:
            part = rem[:ws].strip()
            rem = rem[ws + 1 :].strip()
        else:
            part = rem[:limit].strip()
            rem = rem[limit:].strip()
        if part:
            out.append(part)
    if rem:
        out.append(rem)
    return out


def clean_text_for_tts(raw_text: str, max_chars: int = 500) -> str:
    """Clean Discord markup, URLs, mentions, code blocks, and emojis for natural speech."""
    if not raw_text:
        return ""
    text = raw_text

    # Remove fenced code blocks and unwrap inline code backticks
    text = re.sub(r"```[\s\S]*?```", " ", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)

    # Remove URLs and Discord custom emojis / mentions
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"<a?:[a-zA-Z0-9_]+:[0-9]+>", "", text)
    text = re.sub(r"<@!?[0-9]+>", "", text)
    text = re.sub(r"<@&[0-9]+>", "", text)
    text = re.sub(r"<#[0-9]+>", "", text)

    # Remove Unicode emojis without touching CJK / Japanese Kana / Hangul
    if _emoji_lib is not None:
        text = _emoji_lib.replace_emoji(text, replace="")
    else:
        text = _UNICODE_EMOJI_RE.sub("", text)

    # Strip Discord markdown prefixes & characters
    text = re.sub(r"^\s*>\s?", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_~|`]", "", text)

    # Remove decorative CJK brackets and tildes
    for ch in ("「", "」", "『", "』", "《", "》", "【", "】"):
        text = text.replace(ch, "")
    text = text.replace("～", " ").replace("~", " ")

    # Collapse repeated punctuation while preserving script-appropriate marks and decimals
    text = re.sub(r"!+", "!", text)
    text = re.sub(r"！+", "！", text)
    text = re.sub(r"\?+", "?", text)
    text = re.sub(r"？+", "？", text)
    text = re.sub(r",+", ",", text)
    text = re.sub(r"，+", "，", text)
    text = re.sub(r"。+", "。", text)
    text = re.sub(r"(?:\.{2,}|…+)", "。", text)

    # Collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""

    # Skip pure-punctuation strings (preserve ASCII, CJK, Kana, Bopomofo, Hangul)
    if not re.search(r"[0-9A-Za-z\u3040-\u30FF\u3100-\u312F\u4E00-\u9FFF\uAC00-\uD7AF]", text):
        return ""

    return truncate_for_tts(text, max_chars)


def split_into_speech_chunks(
    text: str,
    max_chunk_chars: int = 45,
    *,
    first_chunk_max_chars: Optional[int] = None,
) -> list[str]:
    """Split sanitized text into natural sentence chunks for low-latency streaming playback."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    limit = max(15, int(max_chunk_chars))
    first_limit = (
        max(15, min(limit, int(first_chunk_max_chars)))
        if first_chunk_max_chars is not None
        else limit
    )
    if len(cleaned) <= first_limit:
        return [cleaned]

    # Split on primary CJK and English sentence boundaries (preserving decimals like 3.14)
    raw_parts = re.split(r"(?<=[。！？；\n])|(?<=[.!?;])(?=\s|$)", cleaned)
    sentences = [p.strip() for p in raw_parts if p and p.strip()]
    if not sentences:
        sentences = [cleaned]

    chunks: list[str] = []
    current = ""
    for sent in sentences:
        # Never merge a second sentence into the very first chunk so Chunk 0 starts playing ASAP
        if not chunks and current:
            chunks.append(current)
            current = ""

        active_limit = first_limit if not chunks else limit
        if len(sent) > active_limit:
            if current:
                chunks.append(current)
                current = ""
            sub_parts = re.split(r"(?<=[，、：])|(?<=[,:;])(?=\s|$)", sent)
            sub_buf = ""
            for sp in sub_parts:
                sp = sp.strip()
                if not sp:
                    continue
                cur_sub_limit = first_limit if not chunks else limit
                if len(sp) > cur_sub_limit:
                    if sub_buf:
                        chunks.append(sub_buf)
                        sub_buf = ""
                        cur_sub_limit = first_limit if not chunks else limit
                    if cur_sub_limit < limit:
                        first_pieces = _split_oversized_piece(sp, cur_sub_limit)
                        if first_pieces:
                            chunks.append(first_pieces[0])
                            rest = sp[len(first_pieces[0]) :].strip()
                            if rest:
                                chunks.extend(_split_oversized_piece(rest, limit))
                    else:
                        chunks.extend(_split_oversized_piece(sp, limit))
                    continue
                sep = " " if (sub_buf and (sub_buf[-1].isascii() or sp[0].isascii())) else ""
                candidate = f"{sub_buf}{sep}{sp}" if sub_buf else sp
                if len(candidate) > cur_sub_limit:
                    if sub_buf:
                        chunks.append(sub_buf)
                    sub_buf = sp
                else:
                    sub_buf = candidate
            if sub_buf:
                chunks.append(sub_buf)
            continue

        candidate = f"{current} {sent}".strip() if current else sent
        if current and len(candidate) > active_limit:
            chunks.append(current)
            current = sent
        else:
            current = candidate

    if current:
        chunks.append(current)
    return [c for c in chunks if c]
