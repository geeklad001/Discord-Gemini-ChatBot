"""Build a local audition catalog or an offline merge plan. Never edit the source catalog."""

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
SELECTION_HASH = "52d9305b800e61ff35537224bdf63662f1fb6cd3f40a077e79b69578b390ab8b"
ORIGINAL_HASH = "bd0d6aeb49ef7490874e9ca651dcaa1ba5da5d243b011ce56f8c7679f07d8aa6"


def checked_bytes(root: Path, relative: str, expected: str) -> bytes:
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Source outside allowed directory")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError(f"Unexpected SHA-256 for {relative}")
    return payload


def stage(lab: Path, source: Path, output: Path, *, merge_plan: bool = False) -> None:
    selection = json.loads(checked_bytes(lab, "selected8/selection.json", SELECTION_HASH))
    catalog = json.loads((source / "voices.json").read_text(encoding="utf-8"))
    existing = catalog["voices"]
    voices = {}
    audio = {}
    for preset in selection["voices"]:
        key = preset["id"]
        if key == "01":
            matches = [
                (vid, entry)
                for vid, entry in existing.items()
                if entry.get("public") is True and entry["name"] == preset["existing_public_voice"]
            ]
            if len(matches) != 1:
                raise ValueError("Expected exactly one existing public voice for 01")
            key, entry = matches[0]
            relative = entry["prompt_audio"]
            if Path(relative).is_absolute() or ".." in Path(relative).parts:
                raise ValueError("Existing voice requires a safe relative path")
            original = checked_bytes(source, relative, ORIGINAL_HASH)
            if not merge_plan:
                audio[relative] = original
            voices[key] = entry
            continue

        relative = f"presets8/{key}.wav"
        if any(vid.strip().casefold() == key.casefold() for vid in existing):
            raise ValueError(f"Existing voice ID conflicts with {key}")
        if (source / relative).exists():
            raise ValueError(f"Existing file conflicts with {relative}")
        audio[relative] = checked_bytes(lab, preset["reference"], preset["sha256"])
        voices[key] = {
            "name": preset["name"],
            "prompt_audio": relative,
            "prompt_text": preset["prompt"],
            "seed": preset["seed"],
            "speed": preset["speed"],
            "nfe_step": preset["steps"],
            "public": True,
        }

    result = {**catalog, "voices": voices | existing} if merge_plan else {"voices": voices}
    if output.parent.resolve() != lab.resolve() or output.exists():
        raise ValueError("Choose a new directory directly under voice_lab")
    with tempfile.TemporaryDirectory(dir=lab) as temp:
        staged = Path(temp) / "catalog"
        for relative, payload in audio.items():
            path = staged / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        (staged / "voices.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staged.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DATA / "tts_voices")
    parser.add_argument("--merge-plan", action="store_true")
    parser.add_argument("--name", help="Fresh directory name under data/voice_lab")
    args = parser.parse_args()
    lab = DATA / "voice_lab"
    destination = lab / (args.name or ("merge10" if args.merge_plan else "staged10"))
    stage(lab, args.source, destination, merge_plan=args.merge_plan)
    print(destination)
