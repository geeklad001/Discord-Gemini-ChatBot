"""Build offline Taiwan MOE《國語辭典簡編本》pronunciation lexicon for F5-TTS.

Downloads g0v/moedict-data `dict-concised.audio.json` (CC BY-ND 3.0 TW), converts
Taiwan Zhuyin readings to F5-TTS `vocab.txt`-validated pinyin, diffs against
`.venv_tts` `pypinyin` (Simplified for `tw_regional`, Traditional for `trad_diff`),
and writes `services/data/moe_tw_lexicon.json.gz`.

Usage (run with .venv_tts):
    .venv_tts\\Scripts\\python.exe scripts/build_moe_tw_lexicon.py
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import subprocess
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MOE_AUDIO_URL = "https://raw.githubusercontent.com/g0v/moedict-data/master/dict-concised.audio.json"
DEFAULT_OUTPUT = PROJECT_ROOT / "services" / "data" / "moe_tw_lexicon.json.gz"

# Skip characters/words handled explicitly by Layer 3 contextual/user rules.
SKIP_CHARS = frozenset(("著", "乾"))
SKIP_WORDS = frozenset(("空白", "角色"))
SANDHI_CHARS = frozenset(("一", "不"))
# Skip specific outdated MOE literary readings where modern Taiwan oral usage
# matches pypinyin (e.g., 播 bo1 instead of bo4, 伐 fa2 instead of fa1).
SKIP_DIFF_PAIRS = frozenset((("播", "bo4"), ("伐", "fa1")))

_INITIALS: dict[str, str] = {
    "ㄅ": "b", "ㄆ": "p", "ㄇ": "m", "ㄈ": "f",
    "ㄉ": "d", "ㄊ": "t", "ㄋ": "n", "ㄌ": "l",
    "ㄍ": "g", "ㄎ": "k", "ㄏ": "h",
    "ㄐ": "j", "ㄑ": "q", "ㄒ": "x",
    "ㄓ": "zh", "ㄔ": "ch", "ㄕ": "sh", "ㄖ": "r",
    "ㄗ": "z", "ㄘ": "c", "ㄙ": "s",
}
_MEDIALS = frozenset(("ㄧ", "ㄨ", "ㄩ"))
_FINALS = frozenset(("ㄚ", "ㄛ", "ㄜ", "ㄝ", "ㄞ", "ㄟ", "ㄠ", "ㄡ", "ㄢ", "ㄣ", "ㄤ", "ㄥ", "ㄦ"))
_TONES: dict[str, str] = {"ˊ": "2", "ˇ": "3", "ˋ": "4", "˙": ""}
_EMPTY_INITIAL_I = frozenset(("zh", "ch", "sh", "r", "z", "c", "s"))

_I_FINAL_NO_INIT: dict[str, str] = {
    "": "yi",
    "ㄚ": "ya", "ㄛ": "yo", "ㄜ": "ye", "ㄝ": "ye",
    "ㄞ": "yai", "ㄠ": "yao", "ㄡ": "you",
    "ㄢ": "yan", "ㄣ": "yin", "ㄤ": "yang", "ㄥ": "ying",
}
_I_FINAL_WITH_INIT: dict[str, str] = {
    "": "i",
    "ㄚ": "ia", "ㄛ": "io", "ㄜ": "ie", "ㄝ": "ie",
    "ㄠ": "iao", "ㄡ": "iu",
    "ㄢ": "ian", "ㄣ": "in", "ㄤ": "iang", "ㄥ": "ing",
}
_U_FINAL_NO_INIT: dict[str, str] = {
    "": "wu",
    "ㄚ": "wa", "ㄛ": "wo", "ㄞ": "wai", "ㄟ": "wei",
    "ㄢ": "wan", "ㄣ": "wen", "ㄤ": "wang", "ㄥ": "weng",
}
_U_FINAL_WITH_INIT: dict[str, str] = {
    "": "u",
    "ㄚ": "ua", "ㄛ": "uo", "ㄞ": "uai", "ㄟ": "ui",
    "ㄢ": "uan", "ㄣ": "un", "ㄤ": "uang", "ㄥ": "ong",
}
_V_FINAL_NO_INIT: dict[str, str] = {
    "": "yu",
    "ㄝ": "yue", "ㄢ": "yuan", "ㄣ": "yun", "ㄥ": "yong",
}
_V_FINAL_JQX: dict[str, str] = {
    "": "u",
    "ㄝ": "ue", "ㄢ": "uan", "ㄣ": "un", "ㄥ": "iong",
}
_V_FINAL_NL: dict[str, str] = {
    "": "v",
    "ㄝ": "ve",
}
_PLAIN_FINAL: dict[str, str] = {
    "ㄚ": "a", "ㄛ": "o", "ㄜ": "e", "ㄝ": "e",
    "ㄞ": "ai", "ㄟ": "ei", "ㄠ": "ao", "ㄡ": "ou",
    "ㄢ": "an", "ㄣ": "en", "ㄤ": "ang", "ㄥ": "eng",
    "ㄦ": "er",
}

_ANNOT_SPLIT_RE = re.compile(r"[（(]")
_SPACE_SPLIT_RE = re.compile(r"[\s\u3000]+")
_NON_HAN_RE = re.compile(r"[^\u4e00-\u9fff]")


def load_f5_vocab() -> set[str]:
    """Load F5-TTS vocab.txt tokens via f5_tts.model.utils (namespace-package safe)."""
    import f5_tts.model.utils as f5_utils

    vocab_path = Path(f5_utils.__file__).resolve().parents[1] / "infer" / "examples" / "vocab.txt"
    if not vocab_path.is_file():
        raise FileNotFoundError(f"Cannot locate F5 vocab.txt at {vocab_path}")
    return {line.strip() for line in vocab_path.read_text(encoding="utf-8").splitlines() if line.strip()}


def normalize_pinyin_token(token: str) -> str:
    """Normalize a tone-numbered pinyin token to match F5-TTS vocab.txt."""
    s = (token or "").strip().lower().replace("u:", "v").replace("ü", "v")
    if s.endswith("5") and len(s) > 1:
        s = s[:-1]
    return s


def _parse_single_zhuyin(chunk: str, neutral: bool, tone: str) -> Optional[str]:
    """Convert one parsed Zhuyin syllable (init + medial + final) to F5 pinyin."""
    if not chunk:
        return None
    idx = 0
    init = ""
    if chunk[idx] in _INITIALS:
        init = _INITIALS[chunk[idx]]
        idx += 1
    medial = ""
    if idx < len(chunk) and chunk[idx] in _MEDIALS:
        medial = chunk[idx]
        idx += 1
    final = ""
    if idx < len(chunk) and chunk[idx] in _FINALS:
        final = chunk[idx]
        idx += 1
    if idx != len(chunk):
        return None

    # Handle rare/special MOE readings like ㄟˊ, ㄛˊ, ㄏ姆, etc.
    if medial == "ㄧ":
        rime = _I_FINAL_WITH_INIT.get(final) if init else _I_FINAL_NO_INIT.get(final)
    elif medial == "ㄨ":
        rime = _U_FINAL_WITH_INIT.get(final) if init else _U_FINAL_NO_INIT.get(final)
    elif medial == "ㄩ":
        if not init:
            rime = _V_FINAL_NO_INIT.get(final)
        elif init in ("j", "q", "x"):
            rime = _V_FINAL_JQX.get(final)
        elif init in ("n", "l"):
            rime = _V_FINAL_NL.get(final)
        else:
            return None
    else:
        if not final:
            if init in _EMPTY_INITIAL_I:
                rime = "i"
            elif init == "m":
                return None  # ㄇ / 呣
            elif init == "n":
                return None
            else:
                return None
        else:
            rime = _PLAIN_FINAL.get(final)

    if rime is None:
        return None

    base = f"{init}{rime}" if (init and not (medial and not init)) else rime
    if not init:
        base = rime
    if neutral:
        return base
    return f"{base}{tone}"


def _split_zhuyin_chunk(raw_chunk: str) -> Optional[list[str]]:
    """Split a contiguous Zhuyin string (no whitespace) into syllable tokens."""
    syllables: list[str] = []
    i = 0
    n = len(raw_chunk)
    while i < n:
        neutral = False
        if raw_chunk[i] == "˙":
            neutral = True
            i += 1
            if i >= n:
                return None
        start = i
        if i < n and raw_chunk[i] in _INITIALS:
            i += 1
        if i < n and raw_chunk[i] in _MEDIALS:
            i += 1
        if i < n and raw_chunk[i] in _FINALS:
            i += 1
        body = raw_chunk[start:i]
        if not body:
            return None
        tone = "1"
        if i < n and raw_chunk[i] in _TONES:
            mark = raw_chunk[i]
            if mark == "˙":
                neutral = True
                tone = ""
            else:
                tone = _TONES[mark]
            i += 1
        syl = _parse_single_zhuyin(body, neutral, tone)
        if syl is None:
            return None
        syllables.append(syl)
    return syllables


def zhuyin_to_pinyin(raw_zhuyin: str) -> Optional[list[str]]:
    """Convert a MOE Zhuyin phrase (with optional （又音） suffix) to F5 pinyin list."""
    clean = _ANNOT_SPLIT_RE.split(raw_zhuyin, maxsplit=1)[0].strip()
    if not clean:
        return None
    parts = [p for p in _SPACE_SPLIT_RE.split(clean) if p]
    if not parts:
        return None
    result: list[str] = []
    for part in parts:
        syls = _split_zhuyin_chunk(part)
        if syls is None:
            return None
        result.extend(syls)
    return result


def convert_to_simplified_via_bot_venv(words: list[str]) -> dict[str, str]:
    """Use .venv's opencc-python-reimplemented (t2s) to convert Traditional words to Simplified."""
    bot_python = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
    if not bot_python.is_file():
        raise FileNotFoundError(f"Bot venv python not found at {bot_python}")
    script = (
        "import json, sys, opencc\n"
        "conv = opencc.OpenCC('t2s')\n"
        "words = json.loads(sys.stdin.read())\n"
        "print(json.dumps({w: conv.convert(w) for w in words}, ensure_ascii=False))\n"
    )
    proc = subprocess.run(
        [str(bot_python), "-c", script],
        input=json.dumps(words, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(proc.stdout)


def compute_diff_map(
    word: str,
    moe_py: list[str],
    ref_py: list[str],
) -> dict[str, str]:
    """Return {str_index: moe_syl} for differing non-sandhi positions."""
    if len(word) != len(moe_py) or len(word) != len(ref_py):
        return {}
    diff: dict[str, str] = {}
    for i, ch in enumerate(word):
        if ch in SANDHI_CHARS:
            continue
        if moe_py[i] != ref_py[i]:
            if (ch, moe_py[i]) in SKIP_DIFF_PAIRS:
                continue
            diff[str(i)] = moe_py[i]
    return diff


def build_lexicon(data: dict[str, str], vocab: set[str]) -> tuple[dict, dict]:
    """Parse MOE dict-concised.audio.json into compact lexicon dict + stats."""
    from pypinyin import Style, lazy_pinyin

    by_word: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    stats: dict[str, int] = defaultdict(int)
    stats["raw_keys"] = len(data)

    for key in data:
        if "." not in key:
            stats["skipped_no_dot"] += 1
            continue
        word, raw_zhuyin = key.split(".", 1)
        word = word.strip()
        if len(word) < 2 or _NON_HAN_RE.search(word):
            stats["skipped_non_multi_han"] += 1
            continue
        if word in SKIP_WORDS or any(ch in SKIP_CHARS for ch in word):
            stats["skipped_reserved"] += 1
            continue
        py = zhuyin_to_pinyin(raw_zhuyin)
        if py is None or len(py) != len(word):
            stats["skipped_parse_or_len"] += 1
            continue
        if any(s not in vocab for s in py):
            stats["skipped_oov"] += 1
            continue
        by_word[word].add(tuple(py))

    unambiguous: dict[str, list[str]] = {}
    for word, readings in by_word.items():
        if len(readings) == 1:
            unambiguous[word] = list(next(iter(readings)))
        else:
            stats["skipped_ambiguous"] += 1

    stats["unambiguous_words"] = len(unambiguous)

    words_list = sorted(unambiguous.keys())
    simp_map = convert_to_simplified_via_bot_venv(words_list)

    tw_regional: dict[str, dict[str, str]] = {}
    trad_diff: dict[str, dict[str, str]] = {}

    for word in words_list:
        moe_py = unambiguous[word]
        simp_word = simp_map.get(word, word)
        trad_ref = [normalize_pinyin_token(s) for s in lazy_pinyin(word, style=Style.TONE3, tone_sandhi=False)]
        simp_ref = [normalize_pinyin_token(s) for s in lazy_pinyin(simp_word, style=Style.TONE3, tone_sandhi=False)]

        d_trad = compute_diff_map(word, moe_py, trad_ref)
        if d_trad:
            trad_diff[word] = d_trad

        d_simp = compute_diff_map(word, moe_py, simp_ref)
        if d_simp:
            tw_regional[word] = d_simp

    stats["tw_regional_count"] = len(tw_regional)
    stats["trad_diff_count"] = len(trad_diff)

    # Keep segmentation word list compact: words that actually appear in either diff table
    # (for Layer 2 FMM matching without pulling 32k unneeded entries).
    segment_words = sorted(set(tw_regional.keys()) | set(trad_diff.keys()))
    stats["segment_words_count"] = len(segment_words)

    payload = {
        "source": "MOE dict-concised (g0v/moedict-data dict-concised.audio.json)",
        "license": "CC BY-ND 3.0 TW",
        "version": 1,
        "tw_regional": tw_regional,
        "trad_diff": trad_diff,
        "segment_words": segment_words,
    }
    return payload, dict(stats)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build offline MOE Taiwan lexicon for F5-TTS.")
    parser.add_argument("--input", type=Path, default=None, help="Optional local dict-concised.audio.json path")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output .json.gz path")
    args = parser.parse_args()

    if args.input and args.input.is_file():
        print(f"Reading local MOE JSON: {args.input}")
        raw_text = args.input.read_text(encoding="utf-8")
    else:
        print(f"Downloading MOE JSON from {MOE_AUDIO_URL} ...")
        req = urllib.request.Request(MOE_AUDIO_URL, headers={"User-Agent": "DiscordGeminiBot-MOE-Builder/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw_text = resp.read().decode("utf-8")

    data = json.loads(raw_text)
    vocab = load_f5_vocab()
    print(f"Loaded {len(data)} MOE keys and {len(vocab)} F5 vocab tokens.")

    payload, stats = build_lexicon(data, vocab)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with gzip.open(args.output, "wb", compresslevel=9) as fh:
        fh.write(raw_json)

    gz_size = args.output.stat().st_size
    print(f"Wrote {args.output} ({gz_size:,} bytes gzipped, {len(raw_json):,} bytes raw)")
    print("Stats:", json.dumps(stats, ensure_ascii=False))

    probes = ["發酵", "蛤蜊", "牛仔褲", "骰子", "液體", "滑稽", "微風", "垃圾", "蝸牛", "星期", "研究", "熟悉", "微笑", "微小"]
    print("\nSample entries:")
    for w in probes:
        print(
            f"  {w}: tw_regional={payload['tw_regional'].get(w)} | trad_diff={payload['trad_diff'].get(w)}"
        )


if __name__ == "__main__":
    main()
