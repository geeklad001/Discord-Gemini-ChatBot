"""Build a local A/B review list from F5 clips and independently decoded Mandarin phones."""

from __future__ import annotations

import argparse
import json
import re
import wave
from pathlib import Path

# The Mandarin CTC adapter emits glide labels and apical vowels in addition to Zhuyin.
_SYLLABLE = re.compile(r"[ㄅ-ㄩ]+[1-5]")
_TONES = str.maketrans({"1": "", "2": "ˊ", "3": "ˇ", "4": "ˋ", "5": "˙"})


def syllables(raw: str) -> list[str]:
    return _SYLLABLE.findall(raw.replace("ㄭ+", "").replace("ㄭ-", ""))


def screen(row: dict, phones: dict[str, str]) -> dict:
    """Check character-aligned targets. Never count a nearby homophone as a hit."""
    chars = re.findall(r"[一-鿿]", row["text"])
    targets = row["targets"]
    positions = row["positions"]
    if not targets or len(positions) != len(targets) or len(set(positions)) != len(targets):
        raise ValueError("Missing or duplicate target positions")
    if any(i < 0 or i >= len(chars) for i in positions):
        raise ValueError("Target outside sentence")
    reasons = []
    scores = {}
    for key in ("before", "after"):
        raw = phones.get(Path(row[key]).stem, "")
        decoded = syllables(raw)
        label = "A" if key == "before" else "B"
        if len(decoded) != len(chars):
            reasons.append(f"{label} 辨識音節數與字數不同，請留意漏字或多音")
            scores[key] = None
            continue
        scores[key] = sum(decoded[i] == expected for i, expected in zip(positions, targets, strict=True))
        if key == "after":
            for i, expected in zip(positions, targets, strict=True):
                if decoded[i] != expected:
                    reasons.append(f"「{chars[i]}」辨識成 {decoded[i].translate(_TONES)}")
    if not row["changed"]:
        reasons.append("兩版輸入拼音相同，作為對照")
    return {
        **row,
        "scores": scores,
        "priority": bool(reasons),
        "reason": "。".join(reasons) or "B 目標字與預期相符，仍可抽聽自然度",
        "readings": [chars[i] + " " + t.translate(_TONES) for i, t in zip(positions, targets, strict=True)],
    }


def build(folder: Path) -> list[dict]:
    rows = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    phones = json.loads((folder / "phones.json").read_text(encoding="utf-8"))
    clips = []
    for row in rows:
        for key in ("before", "after"):
            filename = row[key]
            if not re.fullmatch(r"[a-zA-Z0-9_-]+\.wav", filename):
                raise ValueError("Expected a local WAV filename")
            with wave.open(str(folder / filename)) as stream:
                if not stream.getnframes():
                    raise ValueError("Empty audio")
        clips.append(screen(row, phones))
    clips.sort(key=lambda clip: not clip["priority"])
    data = json.dumps(clips, ensure_ascii=False, indent=2)
    (folder / "clips.js").write_text("window.CLIPS = " + data + ";", encoding="utf-8")
    return clips


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    clips = build(parser.parse_args().folder)
    print(f"Review {sum(item['priority'] for item in clips)} of {len(clips)} pairs")
