"""Apply allowlisted voice effects to synthesized WAV or MP3 clips."""

from __future__ import annotations

import asyncio
import io
import subprocess
import time
import wave
from concurrent.futures import ThreadPoolExecutor

EFFECTS: dict[str, str] = {
    "none": "原聲",
    "radio": "軍事無線電",
    "abyss": "深淵魔王",
    "robot": "機器人",
    "ghost": "幽靈",
    "helium": "氦氣松鼠",
    "megaphone": "擴音器",
    "fairy": "妖精",
    "zombie": "殭屍",
    "duck": "鴨嗓",
    "resonance": "低音共鳴",
    "harmony": "空靈和聲",
    "metallic": "金屬顫音",
}

_EFFECT_IDS = {
    **{label: effect for effect, label in EFFECTS.items()},
    "無線電": "radio",
    "深淵": "abyss",
    "氦氣": "helium",
    "精靈": "fairy",
    "屍吼": "zombie",
}

# The auditioned filters work on 24 kHz mono audio. Apply the same input
# format to other synthesized voices before entering a preset.
_FILTERS = {
    "radio": (
        "highpass=f=540,lowpass=f=2700,acompressor=threshold=0.03:ratio=9:makeup=2.8,"
        "acrusher=bits=6:mix=0.72,tremolo=f=67:d=0.2"
    ),
    "abyss": (
        "asplit=2[low][delay];[low]rubberband=pitch=0.76[pitched];[delay]adelay=33:all=1[delayed];"
        "[pitched][delayed]amix=inputs=2:weights='1 0.48',aecho=0.75:0.8:90|217|405:0.38|0.24|0.12"
    ),
    "robot": "highpass=f=180,lowpass=f=4500,tremolo=f=85:d=0.92,acrusher=bits=7:mix=0.82:samples=2",
    "ghost": "highpass=f=280,aecho=0.75:0.85:93|198|365:0.32|0.25|0.15",
    "helium": "asetrate=33900,aresample=24000,atempo=0.84",
    "megaphone": (
        "highpass=f=420,lowpass=f=4200,acompressor=threshold=0.06:ratio=7,"
        "asoftclip=type=tanh:threshold=0.14,aecho=0.8:0.85:83:0.25"
    ),
    "fairy": "asetrate=26700,aresample=24000,atempo=0.93,aecho=0.8:0.8:62|105:0.2|0.13",
    "zombie": (
        "asetrate=19200,aresample=24000,atempo=1.13,tremolo=f=24:d=0.61,"
        "asoftclip=type=tanh:threshold=0.14,lowpass=f=4300"
    ),
    "duck": (
        "asetrate=29200,aresample=24000,atempo=0.89,highpass=f=470,"
        "equalizer=f=1470:width_type=q:w=1.5:g=8,tremolo=f=13:d=0.42"
    ),
    # Compensate for attenuation from mixing multiple layers before the shared limiter.
    "resonance": (
        "highpass=f=60,asplit=3[front][low][high];"
        "[front]equalizer=f=2600:t=q:w=1.2:g=2.2[core];"
        "[low]rubberband=pitch=0.865,lowpass=f=3500,adelay=24:all=1[lower];"
        "[high]afreqshift=shift=13,highpass=f=330,adelay=49:all=1[upper];"
        "[core][lower][upper]amix=inputs=3:weights='1 0.69 0.39',"
        "aecho=0.85:0.9:67|119|212:0.21|0.14|0.078,volume=10dB"
    ),
    "harmony": (
        "highpass=f=78,asplit=3[main][mind][air];[main]adelay=180:all=1[body];"
        # Mirror the audition's reverse echo around 180 ms without buffering the entire clip.
        "[mind]highpass=f=265,lowpass=f=4700,afreqshift=shift=-9,"
        "aecho=0.18:0.85:46|88|132|180:0.32|0.44|0.59|0.67[pre];"
        "[air]rubberband=pitch=1.1892,highpass=f=580,lowpass=f=5800,adelay=213:all=1,"
        "chorus=0.7:0.85:36|57:0.4|0.28:0.5|0.36:2|1.8[halo];"
        "[body][pre][halo]amix=inputs=3:weights='0.88 0.88 0.54',"
        "aecho=0.85:0.85:87|159|234|326|459:0.29|0.23|0.17|0.12|0.066,volume=12dB"
    ),
    "metallic": (
        "highpass=f=65,asplit=4[core][sub][p][m];"
        "[sub]rubberband=pitch=0.78,lowpass=f=2900,adelay=37:all=1[depth];"
        "[p]afreqshift=shift=39,highpass=f=200,lowpass=f=4200,adelay=12:all=1[plus];"
        "[m]afreqshift=shift=-36,highpass=f=150,lowpass=f=3800,adelay=20:all=1[minus];"
        "[core][depth][plus][minus]amix=inputs=4:weights='0.83 0.84 0.46 0.46',"
        "aecho=0.85:0.88:51|97|154|239|325:0.32|0.22|0.16|0.11|0.068,volume=11.5dB"
    ),
}

_SAMPLE_RATE = 24_000
_SAMPLE_BYTES = 2
_MAX_INPUT_BYTES = 8 * 1024 * 1024
_MAX_SECONDS = 120
_TIMEOUT_SECONDS = 8.0
_EFFECT_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tts-effects")


def normalize_effect(value: object) -> str:
    """Return a canonical preset ID, defaulting to the original voice."""
    if not isinstance(value, str):
        return "none"
    key = value.strip().lower()
    return key if key in EFFECTS else _EFFECT_IDS.get(key, "none")


def normalize_strength(value: object) -> int:
    """Clamp an effect strength to 0–100, with 100 as the legacy default."""
    try:
        if isinstance(value, (int, float, str)) and not isinstance(value, bool):
            return max(0, min(100, int(value)))
    except (ValueError, OverflowError):
        pass
    return 100


def _filter_graph(effect: str, strength: int) -> str:
    prepare = f"[0:a:0]aresample={_SAMPLE_RATE},aformat=sample_fmts=fltp:channel_layouts=mono"
    wet = f"volume=0.65,{_FILTERS[effect]},aresample={_SAMPLE_RATE},asetpts=N/SR/TB"
    limit = "alimiter=limit=0.79:attack=5:release=50:level=false:latency=true[out]"
    if strength == 100:
        return f"{prepare},{wet},{limit}"
    wet_gain = strength / 100
    # Align the original speech with the main voice after the harmony pre-echo.
    dry = "[dry]adelay=180:all=1[aligned];[aligned]" if effect == "harmony" else "[dry]"
    return (
        f"{prepare},asetpts=N/SR/TB,asplit=2[dry][send];[send]{wet}[wet];"
        f"{dry}[wet]amix=inputs=2:weights='{1 - wet_gain:.2f} {wet_gain:.2f}':"
        f"duration=longest:normalize=0,{limit}"
    )


def _render_effect(audio: bytes, audio_format: str, graph: str, deadline: float) -> bytes:
    timeout = deadline - time.monotonic()
    if timeout <= 0:
        raise TimeoutError("FFmpeg audio effect timed out.")
    result = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-xerror",
            "-protocol_whitelist", "pipe", "-threads", "1", "-f", audio_format, "-i", "pipe:0",
            "-filter_complex_threads", "1", "-filter_complex", graph, "-map", "[out]",
            "-ac", "1", "-ar", str(_SAMPLE_RATE), "-t", str(_MAX_SECONDS),
            "-f", "s16le", "pipe:1",
        ],
        input=audio,
        capture_output=True,
        timeout=timeout,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()[:240]
        raise RuntimeError(f"FFmpeg audio effect failed ({result.returncode}): {message}")

    pcm = result.stdout
    if not pcm or len(pcm) >= _MAX_SECONDS * _SAMPLE_RATE * _SAMPLE_BYTES:
        raise ValueError("Audio effect output is empty or exceeds the duration limit.")

    # Write the final sample count into the WAV header. A WAV muxed directly
    # to FFmpeg's stdout pipe cannot update the header after encoding.
    output = io.BytesIO()
    with wave.open(output, "wb") as writer:
        writer.setparams((1, _SAMPLE_BYTES, _SAMPLE_RATE, 0, "NONE", ""))
        writer.writeframes(pcm)
    return output.getvalue()


async def apply_effect(audio: bytes, ext: str, effect: str, strength: int) -> tuple[bytes, str]:
    """Render one preset outside the event loop, or preserve the exact bypass bytes."""
    effect = normalize_effect(effect)
    strength = normalize_strength(strength)
    if effect == "none" or strength == 0:
        return audio, ext

    audio_format = ext.lower().lstrip(".")
    if audio_format not in {"wav", "mp3"}:
        raise ValueError("Audio effects support WAV and MP3 input.")
    if not audio or len(audio) > _MAX_INPUT_BYTES:
        raise ValueError("Audio effect input is empty or exceeds the size limit.")

    deadline = time.monotonic() + _TIMEOUT_SECONDS
    loop = asyncio.get_running_loop()
    result = await asyncio.wait_for(
        loop.run_in_executor(
            _EFFECT_WORKERS, _render_effect, audio, audio_format, _filter_graph(effect, strength), deadline
        ),
        timeout=_TIMEOUT_SECONDS,
    )
    return result, "wav"
