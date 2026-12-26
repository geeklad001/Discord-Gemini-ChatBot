"""Offline-first CPU-only g2pW ONNX wrapper for F5-TTS Traditional Chinese polyphones.

Keeps GPU VRAM usage at 0 GB (strictly `use_cuda=False`) and avoids Windows
DataLoader multiprocessing hangs (`num_workers=0`).
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
G2PW_MODEL_URL = "https://huggingface.co/YC-Chen/g2pW/resolve/main/G2PWModel-v2-onnx.zip"
G2PW_TOKENIZER_REPO = "bert-base-chinese"
_REQUIRED_MODEL_FILES = ("version", "g2pw.onnx", "config.py", "POLYPHONIC_CHARS.txt", "MONOPHONIC_CHARS.txt")
_SANDHI_CHARS = frozenset(("一", "不"))


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").split("#", 1)[0].strip().lower()
    if not raw:
        return default
    if raw in ("true", "1", "yes", "on"):
        return True
    if raw in ("false", "0", "no", "off"):
        return False
    return default


def is_g2pw_enabled() -> bool:
    """Dynamically check whether g2pW context disambiguation is enabled."""
    return _env_bool("F5_ENABLE_G2PW", True)


def get_g2pw_model_dir() -> Path:
    """Resolve g2pW ONNX model directory dynamically (supports F5_G2PW_MODEL_DIR)."""
    raw = os.getenv("F5_G2PW_MODEL_DIR", "").strip()
    if raw:
        return Path(raw).resolve()
    return (PROJECT_ROOT / "data" / "tts_models" / "g2pw").resolve()


def load_f5_vocab() -> set[str]:
    """Load F5-TTS vocab.txt tokens via f5_tts.model.utils (namespace-package safe)."""
    try:
        import f5_tts.model.utils as f5_utils

        vocab_path = Path(f5_utils.__file__).resolve().parents[1] / "infer" / "examples" / "vocab.txt"
        if vocab_path.is_file():
            return {
                line.strip()
                for line in vocab_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            }
    except Exception:
        pass
    return set()


def normalize_g2pw_pinyin(token: Optional[str], vocab: Optional[set[str]] = None) -> Optional[str]:
    """Normalize a g2pW pinyin syllable to match F5-TTS vocab.txt, returning None on OOV."""
    if not token:
        return None
    s = str(token).strip().lower().replace("u:", "v").replace("ü", "v")
    if s.endswith("5") and len(s) > 1:
        s = s[:-1]
    if not s:
        return None
    if vocab and s not in vocab:
        return None
    return s


def _has_complete_model(model_dir: Path) -> bool:
    return model_dir.is_dir() and all((model_dir / fname).is_file() for fname in _REQUIRED_MODEL_FILES)


def _has_complete_tokenizer(tokenizer_dir: Path) -> bool:
    return tokenizer_dir.is_dir() and (
        (tokenizer_dir / "vocab.txt").is_file() or (tokenizer_dir / "tokenizer.json").is_file()
    )


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """Extract a zip archive safely, blocking path traversal."""
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_path = (dest_resolved / info.filename).resolve()
            if not member_path.is_relative_to(dest_resolved):
                raise ValueError(f"Unsafe zip member path: {info.filename}")
        zf.extractall(dest_resolved)


class G2PWManager:
    """Thread-safe lazy loader for CPU-only g2pW ONNX inference."""

    def __init__(self, model_dir: Optional[Path] = None):
        self._explicit_model_dir = Path(model_dir).resolve() if model_dir is not None else None
        self._lock = threading.Lock()
        self._converter: Any = None
        self._vocab: Optional[set[str]] = None
        self._load_failed: bool = False

    @property
    def model_dir(self) -> Path:
        return self._explicit_model_dir if self._explicit_model_dir is not None else get_g2pw_model_dir()

    @property
    def tokenizer_dir(self) -> Path:
        return self.model_dir / "tokenizer"

    def ensure_model_downloaded(self, *, allow_download: bool = True) -> bool:
        """Ensure G2PWModel-v2-onnx and bert-base-chinese tokenizer exist locally."""
        model_dir = self.model_dir
        tok_dir = self.tokenizer_dir
        model_ready = _has_complete_model(model_dir)
        tok_ready = _has_complete_tokenizer(tok_dir)
        if model_ready and tok_ready:
            return True
        if not allow_download:
            return False

        model_dir.parent.mkdir(parents=True, exist_ok=True)
        if not model_ready:
            print(f"📦 正在下載 g2pW ONNX 模型至 {model_dir} ...")
            with tempfile.TemporaryDirectory(dir=str(model_dir.parent)) as tmp_str:
                tmp_root = Path(tmp_str)
                zip_path = tmp_root / "G2PWModel-v2-onnx.zip"
                req = urllib.request.Request(
                    G2PW_MODEL_URL,
                    headers={"User-Agent": "DiscordGeminiBot-g2pW/1.0"},
                )
                with urllib.request.urlopen(req, timeout=180) as resp, open(zip_path, "wb") as out:
                    shutil.copyfileobj(resp, out)
                extract_root = tmp_root / "extracted"
                extract_root.mkdir(parents=True, exist_ok=True)
                _safe_extract_zip(zip_path, extract_root)
                # Locate the extracted directory containing g2pw.onnx
                found = list(extract_root.rglob("g2pw.onnx"))
                if not found:
                    raise FileNotFoundError("Downloaded g2pW archive does not contain g2pw.onnx")
                src_dir = found[0].parent
                if model_dir.exists():
                    for item in src_dir.iterdir():
                        target = model_dir / item.name
                        if target.exists():
                            if target.is_dir():
                                shutil.rmtree(target)
                            else:
                                target.unlink()
                        shutil.move(str(item), str(target))
                else:
                    shutil.move(str(src_dir), str(model_dir))
            print("✅ g2pW ONNX 模型下載完成。")

        if not _has_complete_tokenizer(tok_dir):
            print(f"📦 正在快取 {G2PW_TOKENIZER_REPO} tokenizer 至 {tok_dir} ...")
            from transformers import BertTokenizer

            tok = BertTokenizer.from_pretrained(G2PW_TOKENIZER_REPO)
            tok_dir.mkdir(parents=True, exist_ok=True)
            tok.save_pretrained(str(tok_dir))
            print("✅ g2pW tokenizer 快取完成。")

        return _has_complete_model(model_dir) and _has_complete_tokenizer(tok_dir)

    def _ensure_loaded_unlocked(self, *, allow_download: bool = True) -> bool:
        if self._converter is not None:
            return True
        if self._load_failed:
            return False
        try:
            if not self.ensure_model_downloaded(allow_download=allow_download):
                return False
            from g2pw.api import G2PWConverter

            conv = G2PWConverter(
                model_dir=str(self.model_dir),
                style="pinyin",
                model_source=str(self.tokenizer_dir),
                num_workers=0,
                turnoff_tqdm=True,
                enable_non_tradional_chinese=True,
                use_cuda=False,
            )
            # g2pw 0.1.2 treats num_workers=0 as falsy and falls back to config.num_workers.
            # Force 0 explicitly to prevent Windows DataLoader multiprocessing hangs.
            conv.num_workers = 0
            self._vocab = load_f5_vocab()
            self._converter = conv
            return True
        except Exception as exc:
            self._load_failed = True
            print(f"⚠️ g2pW ONNX 載入失敗，將降級為離線辭典與規則層: {exc}")
            return False

    def is_loaded(self) -> bool:
        return self._converter is not None

    def predict_sentence_pinyin(
        self,
        sentence: str,
        *,
        allow_download: bool = False,
    ) -> Optional[list[Optional[str]]]:
        """Predict per-character F5-compatible pinyin for `sentence`, or None if unavailable."""
        if not sentence or not is_g2pw_enabled():
            return None
        with self._lock:
            if not self._ensure_loaded_unlocked(allow_download=allow_download):
                return None
            try:
                raw_results = self._converter([sentence])
            except Exception as exc:
                print(f"⚠️ g2pW 推論失敗，將降級為離線辭典與規則層: {exc}")
                return None
            if not raw_results or len(raw_results[0]) != len(sentence):
                return None
            vocab = self._vocab
            out: list[Optional[str]] = []
            for ch, pred in zip(sentence, raw_results[0], strict=True):
                if ch in _SANDHI_CHARS or not ("\u4e00" <= ch <= "\u9fff"):
                    out.append(None)
                else:
                    out.append(normalize_g2pw_pinyin(pred, vocab))
            return out

    def unload(self) -> None:
        """Release CPU RAM held by the ONNX session and tokenizer."""
        with self._lock:
            self._converter = None
            self._load_failed = False


g2pw_manager = G2PWManager()
