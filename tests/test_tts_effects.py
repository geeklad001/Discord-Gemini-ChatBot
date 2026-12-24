import io
import math
import shutil
import struct
import subprocess
import unittest
import wave

from engines.tts.effects import EFFECTS, apply_effect, normalize_effect, normalize_strength


def _make_wav(gain: float = 1.0) -> bytes:
    stream = io.BytesIO()
    sample_rate = 24_000
    samples = [
        int(gain * (20_000 * math.sin(math.tau * 230 * i / sample_rate)
                    + 11_000 * math.sin(math.tau * 1290 * i / sample_rate)))
        for i in range(sample_rate // 2)
    ]
    with wave.open(stream, "wb") as audio:
        audio.setparams((1, 2, sample_rate, 0, "NONE", ""))
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return stream.getvalue()


class TtsEffectSettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_removed_effects_revert_to_original_audio(self):
        for old in (
            "alien", "cathedral", "vintage", "underwater", "shadow", "spell",
            "外星波動", "老電台", "水底", "大教堂", "幽影", "古老咒語",
        ):
            self.assertNotIn(old, EFFECTS)
            self.assertNotIn(old, EFFECTS.values())
            self.assertEqual(normalize_effect(old), "none")
            self.assertEqual(await apply_effect(b"dry", "mp3", old, 100), (b"dry", "mp3"))

    def test_normalization(self):
        for effect, label in EFFECTS.items():
            self.assertEqual(normalize_effect(effect.upper()), effect)
            self.assertEqual(normalize_effect(label), effect)
        self.assertEqual(normalize_effect(" 無線電 "), "radio")
        self.assertEqual(normalize_effect("屍吼"), "zombie")
        self.assertEqual(normalize_effect("amovie=/some/path"), "none")
        for value, expected in ((-1, 0), ("45", 45), (101, 100), (None, 100), ("invalid", 100)):
            self.assertEqual(normalize_strength(value), expected)

    async def test_bypass_preserves_bytes_and_extension(self):
        audio = b"audio contents"
        self.assertEqual(await apply_effect(audio, ".MP3", "none", 100), (audio, ".MP3"))
        self.assertEqual(await apply_effect(audio, "mp3", "radio", 0), (audio, "mp3"))
        self.assertEqual(await apply_effect(audio, "wav", "not-a-preset", 80), (audio, "wav"))

    async def test_rejects_unsupported_input_before_processing(self):
        with self.assertRaises(ValueError):
            await apply_effect(b"audio contents", "concat", "radio", 100)
        with self.assertRaises(ValueError):
            await apply_effect(b"", "wav", "radio", 100)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is unavailable")
class TtsEffectFfmpegTests(unittest.IsolatedAsyncioTestCase):
    def assertPlayableWav(self, data: bytes, ext: str):
        self.assertEqual(ext, "wav")
        with wave.open(io.BytesIO(data)) as audio:
            self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()), (1, 2, 24_000))
            frames = audio.getnframes()
            self.assertGreater(frames, 0)
            self.assertLess(frames, 24_000 * 1.35)
            payload = audio.readframes(frames)
        samples = struct.unpack(f"<{frames}h", payload)
        self.assertGreater(max(samples), 0)
        self.assertLessEqual(max(map(abs, samples)), 26_000)
        return samples

    async def test_presets_render_at_full_and_partial_strength(self):
        source = _make_wav()
        for effect in EFFECTS:
            if effect == "none":
                continue
            with self.subTest(effect=effect):
                partial = await apply_effect(source, "wav", effect, 40)
                full = await apply_effect(source, "wav", effect, 100)
                self.assertPlayableWav(*partial)
                self.assertPlayableWav(*full)
                self.assertNotEqual(partial, full)

    async def test_harmony_keeps_the_dry_voice_aligned_after_the_pre_echo(self):
        # Leave headroom so the lookahead limiter doesn't change the ratio.
        source = _make_wav(gain=0.25)
        partial = self.assertPlayableWav(*await apply_effect(source, "wav", "harmony", 35))
        full = self.assertPlayableWav(*await apply_effect(source, "wav", "harmony", 100))
        # Only the pre-echo contributes before the main voice starts.
        lead = 24_000 * 180 // 1000
        self.assertGreater(max(map(abs, full[:lead])), 100)
        pairs = zip(partial[:lead], full[:lead], strict=True)
        self.assertLess(max(abs(p - 0.35 * f) for p, f in pairs), 3)
        self.assertGreater(max(map(abs, partial[lead:lead + 2400])), 2500)

    async def test_mp3_input_is_supported(self):
        source = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0", "-f", "mp3", "pipe:1"],
            input=_make_wav(), capture_output=True, check=True, timeout=5,
        ).stdout
        for effect in ("radio", "resonance", "harmony", "metallic"):
            with self.subTest(effect=effect):
                self.assertPlayableWav(*await apply_effect(source, "mp3", effect, 50))

    async def test_corrupt_audio_raises_for_caller_to_handle(self):
        with self.assertRaisesRegex(RuntimeError, "FFmpeg"):
            await apply_effect(b"corrupt WAV", "wav", "radio", 100)
