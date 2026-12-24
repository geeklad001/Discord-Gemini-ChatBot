"""Bounded local WAV checks and opt-in offline transcription for voice auditions."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import subprocess
import sys
import wave
from array import array
from pathlib import Path


def _pcm(wav: bytes) -> tuple[bytes, int, int]:
    if not wav or len(wav) > 8 * 1024 * 1024:
        raise ValueError("音檔空白或超過 8 MiB。")
    try:
        with wave.open(io.BytesIO(wav), "rb") as source:
            channels, width, rate, frames, *_ = source.getparams()
            if width != 2 or channels not in (1, 2) or not 8000 <= rate <= 96000:
                raise ValueError("僅支援 8–96 kHz 的單聲道或雙聲道 16 位元 PCM WAV。")
            if not 0 < frames <= 120 * rate:
                raise ValueError("音檔沒有取樣點或超過 120 秒。")
            pcm = source.readframes(frames)
            if len(pcm) != frames * channels * width:
                raise ValueError("音檔內容不完整。")
            return pcm, rate, channels
    except (wave.Error, EOFError, OSError) as exc:
        raise ValueError("無法讀取 WAV 音檔。") from exc


async def process_clip(wav: bytes, *, effect: str, intensity: int, pitch: int) -> bytes:
    """Apply the same pitch and effect chain used for F5 playback in Discord."""
    from engines.tts.catalog import apply_wav_pitch_shift
    from engines.tts.effects import EFFECTS, apply_effect

    if not isinstance(effect, str) or effect not in EFFECTS:
        raise ValueError("未知的音效。")
    if type(intensity) is not int or not 0 <= intensity <= 100:
        raise ValueError("音效強度必須為 0 到 100 的整數。")
    if type(pitch) is not int or not -30 <= pitch <= 30:
        raise ValueError("音高必須為 -30 到 30 的整數。")
    _pcm(wav)
    if pitch:
        shifted = await apply_wav_pitch_shift(wav, pitch)
        if shifted is wav:  # The Discord client falls back to the input on FFmpeg failure.
            raise RuntimeError("無法調整音高，請確認 FFmpeg 安裝正常。")
        wav = shifted
    rendered, _ = await apply_effect(wav, "wav", effect, intensity)
    return rendered


def inspect_clip(wav: bytes) -> dict:
    """Measure 10 ms peak windows, counting either channel as active above -40 dBFS."""
    pcm, rate, channels = _pcm(wav)
    samples = array("h", pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    seconds = len(samples) / (channels * rate)
    window = (rate // 100) * channels
    levels = [max(map(abs, samples[i:i + window])) for i in range(0, len(samples), window)]
    first = next((i for i, peak in enumerate(levels) if peak >= 328), None)
    flags = []
    if first is None:
        leading = trailing = round(seconds * 1000)
        flags.append("全段音量過低，請試聽確認。")
    else:
        last = len(levels) - next(i for i, peak in enumerate(reversed(levels)) if peak >= 328)
        leading = round(first * window * 1000 / (rate * channels))
        trailing = round(max(0, len(samples) - last * window) * 1000 / (rate * channels))
        if leading >= 1200:
            flags.append("開頭靜音超過一秒，請確認起音。")
        if trailing >= 800:
            flags.append("句尾靜音偏長。")
    step = (len(levels) + 239) // 240
    peaks = [round(max(levels[i:i + step]) / 32768, 5) for i in range(0, len(levels), step)]
    return {
        "seconds": round(seconds, 4), "leading_ms": leading, "trailing_ms": trailing,
        "peaks": peaks, "flags": flags,
    }


def _repeat_flags(text: str, transcript: str) -> list[str]:
    # Whisper often emits homophones. Compare the cadence of repeated units,
    # without claiming the transcription proves a pronunciation error.
    expected = re.sub(r"[\W_]+", "", text.casefold())
    heard = re.sub(r"[\W_]+", "", transcript.casefold())
    match = re.fullmatch(r"(.{1,8}?)\1{2,}", expected)
    if not match:
        return []
    unit = len(match[1])
    count = len(expected) // unit
    if len(heard) % unit == 0 and heard == heard[:unit] * (len(heard) // unit):
        observed = len(heard) // unit
        if observed == count:
            return []
        return [f"預期重複 {count} 次，辨識結果疑似 {observed} 次，請試聽確認。"]
    return [f"辨識結果無法確認是否重複 {count} 次，請試聽。"]


async def transcribe_clip(wav: bytes, text: str) -> dict:
    """Transcribe one short clip in the optional F5 environment without retaining it."""
    pcm, rate, channels = _pcm(wav)
    if len(pcm) > 30 * rate * channels * 2:
        return {"transcript": None, "flags": ["超過 30 秒，略過離線辨識。"]}
    if not pcm.strip(b"\0"):
        return {"transcript": None, "flags": ["全段靜音，略過離線辨識。"]}
    python = Path(__file__).resolve().parents[1] / ".venv_tts" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", CUDA_VISIBLE_DEVICES="",
               HF_HUB_DISABLE_PROGRESS_BARS="1", OMP_NUM_THREADS="2")
    try:
        worker = await asyncio.create_subprocess_exec(
            str(python), "-I", str(Path(__file__).resolve()), env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            result, _ = await asyncio.wait_for(worker.communicate(wav), timeout=60)
        finally:
            if worker.returncode is None:
                try:
                    worker.kill()
                except ProcessLookupError:
                    pass
                await worker.wait()
        transcript = json.loads(result) if not worker.returncode else None
        if isinstance(transcript, str) and transcript.strip():
            return {"transcript": transcript, "flags": _repeat_flags(text, transcript)}
    except TimeoutError:
        return {"transcript": None, "flags": ["離線辨識逾時，請試聽確認。"]}
    except (OSError, ValueError):
        pass
    return {"transcript": None, "flags": ["離線辨識未取得結果，請確認本機 Whisper tiny 快取或改用試聽。"]}


if __name__ == "__main__":
    # Only this isolated .venv_tts process imports the model dependencies.
    import soundfile as sf
    import torch
    from scipy.signal import resample_poly
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    torch.set_num_threads(2)
    audio, sr = sf.read(io.BytesIO(sys.stdin.buffer.read(8 * 1024 * 1024)), dtype="float32", always_2d=True)
    audio = resample_poly(audio.mean(axis=1), 16000, sr)
    processor = WhisperProcessor.from_pretrained("openai/whisper-tiny", local_files_only=True)
    model = WhisperForConditionalGeneration.from_pretrained("openai/whisper-tiny", local_files_only=True)
    inputs = processor(audio, sampling_rate=16000, return_tensors="pt", return_attention_mask=True)
    with torch.inference_mode():
        output = model.generate(**inputs, language="zh", task="transcribe", num_beams=3, max_new_tokens=128)
    print(json.dumps(processor.batch_decode(output, skip_special_tokens=True)[0].strip()))
