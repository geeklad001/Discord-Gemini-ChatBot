"""Per-request Taiwan Mandarin word readings for the standalone F5 service."""

from __future__ import annotations

import re
from typing import Any

# Only replace the specified character positions. Leave F5's other syllables intact.
BASE_READINGS: dict[str, dict[int, str]] = {
    "垃圾": {0: "le4", 1: "se4"},
    "蝸牛": {0: "gua1"},
    "角色": {0: "jiao3"},
    "音樂": {1: "yue4"},
    "配樂": {1: "yue4"},
    "星期": {1: "qi2"},
    "日期": {1: "qi2"},
    "期待": {0: "qi2"},
    "假期": {1: "qi2"},
    "期間": {0: "qi2"},
    "企業": {0: "qi4"},
    "企劃": {0: "qi4"},
    "危險": {0: "wei2"},
    "危機": {0: "wei2"},
    "微波": {0: "wei2"},
    "暫時": {0: "zhan4"},
    "打擊": {1: "ji2"},
}

POLYPHONE_READINGS: dict[str, dict[int, str]] = {
    "銀行": {1: "hang2"},
    "行業": {0: "hang2"},
    "行員": {0: "hang2"},
    "行長": {0: "hang2"},
    "重複": {0: "chong2"},
    "重來": {0: "chong2"},
    "重新": {0: "chong2"},
    "重播": {0: "chong2"},
    "樂團": {0: "yue4"},
    "樂器": {0: "yue4"},
    "樂曲": {0: "yue4", 1: "qu3"},
    "輕快樂曲": {2: "yue4", 3: "qu3"},
    "樂隊": {0: "yue4"},
    "古典樂": {2: "yue4"},
    "管弦樂": {2: "yue4"},
    "聲樂": {1: "yue4"},
}

REGIONAL_READINGS: dict[str, dict[int, str]] = {
    "質量": {0: "zhi2"},
    "品質": {1: "zhi2"},
    "研究": {1: "jiu4"},
    "暫停": {0: "zhan4"},
    "熟悉": {0: "shou2"},
    "熟練": {0: "shou2"},
    "延期": {1: "qi2"},
    "突然": {0: "tu2"},
    "材質": {1: "zhi2"},
    "性質": {1: "zhi2"},
    "突破": {0: "tu2"},
    "微笑": {0: "wei2"},
    "攻擊": {1: "ji2"},
    "反擊": {1: "ji2"},
}

READINGS = BASE_READINGS | POLYPHONE_READINGS | REGIONAL_READINGS
WORDS = re.compile("|".join(map(re.escape, sorted(READINGS, key=len, reverse=True))))
_OVERLAPPING_WORDS = re.compile(f"(?=({WORDS.pattern}))")

# Keep the reading of a character in these contexts when a phrase from the
# polyphone list also starts there, e.g. 快樂+團隊 and 體重+複查.
_PROTECTED_SYLLABLES = {
    **dict.fromkeys(("快樂", "娛樂", "歡樂", "喜樂", "安樂", "作樂", "享樂"), 1),
    **dict.fromkeys(("步行", "遊行", "飛行", "旅行", "執行", "通行", "進行", "航行", "運行", "現行"), 1),
    **dict.fromkeys(("尊重", "敬重", "注重", "看重", "著重", "側重", "嚴重", "過重", "慎重", "保重", "重重"), 1),
    "體重複查": 1,
    "體重複測": 1,
}
_PROTECTED_WORDS = re.compile(
    "(?=(" + "|".join(map(re.escape, sorted(_PROTECTED_SYLLABLES, key=len, reverse=True))) + "))"
)


def apply_readings(prompt: str, sentence: str, tokens: list[str]) -> list[str]:
    """Align source characters to F5 tokens, ignoring inserted spaces. Fail closed on drift."""
    source = prompt + sentence
    chars = [i for i, char in enumerate(source) if not char.isspace()]
    positions = [i for i, token in enumerate(tokens) if not token.isspace()]
    if len(chars) != len(positions):
        return tokens
    offsets = dict(zip(chars, positions, strict=True))
    protected = {
        match.start() + _PROTECTED_SYLLABLES[match[1]]
        for match in _PROTECTED_WORDS.finditer(sentence)
    }
    result = tokens.copy()
    for match in _OVERLAPPING_WORDS.finditer(sentence):
        word = match[1]
        start = match.start()
        reading = READINGS[word]
        if word in POLYPHONE_READINGS and start in protected:
            continue
        if word == "銀行" and sentence[start - 1:start + 3] == "金銀行業":
            continue
        for delta, syllable in reading.items():
            result[offsets[len(prompt) + start + delta]] = syllable
    return result


class PronunciationModel:
    """Wrap only this request's sample calls, including F5's concurrent chunk workers."""

    def __init__(self, model: Any, prompt: str, chunks: list[str], tokenize):
        self._model = model
        self._readings: dict[tuple[str, ...], list[str]] = {}
        for chunk in chunks:
            original = tokenize([prompt + chunk])[0]
            key = tuple(original)
            target = apply_readings(prompt, chunk, original)
            # Distinct homophone chunks may have identical model input. Keep the
            # original reading for ambiguous keys rather than changing both.
            if self._readings.setdefault(key, target) != target:
                self._readings[key] = original

    def sample(self, *, text: list[list[str]], **kwargs):
        adjusted = [self._readings.get(tuple(row), row) for row in text]
        return self._model.sample(text=adjusted, **kwargs)
