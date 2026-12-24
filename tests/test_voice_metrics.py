import asyncio
import io
import json
import unittest
import wave
from unittest.mock import AsyncMock, Mock, patch

from services import voice_metrics as metrics


def _silence(ms=1000, channels=1):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as writer:
        writer.setparams((channels, 2, 24000, 0, "NONE", ""))
        writer.writeframes(bytes(48 * channels * ms))
    return stream.getvalue()


class VoiceMetricsTests(unittest.IsolatedAsyncioTestCase):
    def test_silence_and_waveform_limits(self):
        result = metrics.inspect_clip(_silence(3000, 2))
        self.assertEqual(result["seconds"], 3)
        self.assertEqual(result["leading_ms"], 3000)
        self.assertEqual(result["trailing_ms"], 3000)
        self.assertLessEqual(len(result["peaks"]), 240)
        self.assertEqual(max(result["peaks"]), 0)
        self.assertTrue(result["flags"])

    def test_stereo_peak_and_edge_silence(self):
        # Mock the peak at the right channel of one window. The input is silent.
        levels = [0] * (48 * 2200)
        levels[48 * 1300 + 1] = -32768
        with patch.object(metrics, "array", return_value=levels):
            result = metrics.inspect_clip(_silence(2200, 2))
        self.assertEqual(result["leading_ms"], 1300)
        self.assertEqual(result["trailing_ms"], 890)
        self.assertEqual(max(result["peaks"]), 1)
        self.assertEqual(len(result["flags"]), 2)

    async def test_invalid_audio_and_parameters(self):
        for wav in (b"bad", _silence()[:-2], bytes(8 * 1024**2 + 1), _silence(120001)):
            with self.assertRaises(ValueError):
                metrics.inspect_clip(wav)
        for fx, strength, pitch in (("other", 0, 0), ("none", 101, 0), ("none", True, 0), ("none", 0, -31)):
            with self.assertRaises(ValueError):
                await metrics.process_clip(_silence(), effect=fx, intensity=strength, pitch=pitch)

    async def test_pitch_then_effect_and_bypass(self):
        wav = _silence()
        self.assertIs(await metrics.process_clip(wav, effect="none", intensity=100, pitch=0), wav)
        with (
            patch("engines.tts.catalog.apply_wav_pitch_shift", return_value=b"shifted") as shift,
            patch("engines.tts.effects.apply_effect", return_value=(wav, "wav")) as effect,
        ):
            await metrics.process_clip(wav, effect="radio", intensity=73, pitch=-4)
            shift.assert_awaited_once_with(wav, -4)
            effect.assert_awaited_once_with(b"shifted", "wav", "radio", 73)
            shift.return_value = wav
            with self.assertRaises(RuntimeError):
                await metrics.process_clip(wav, effect="none", intensity=0, pitch=1)

    async def test_asr_avoids_silence_and_overlength_input(self):
        with patch("asyncio.create_subprocess_exec") as spawn:
            for duration in (2000, 30001):
                result = await metrics.transcribe_clip(_silence(duration), "測試")
                self.assertIsNone(result["transcript"])
                self.assertTrue(result["flags"])
            spawn.assert_not_called()

    @patch.object(metrics, "_pcm", return_value=(b"mock", 24000, 1))
    async def test_repeat_count_tracks_homophones(self, _pcm):
        worker = Mock(returncode=0, communicate=AsyncMock())
        with patch("asyncio.create_subprocess_exec", return_value=worker) as spawn:
            for heard, flagged in (("羊毛羊毛羊毛", False), ("羊毛，羊毛", True), ("開頭妖貓妖貓妖貓", True)):
                worker.communicate.return_value = (json.dumps(heard).encode(), b"")
                result = await metrics.transcribe_clip(b"mock", "妖貓妖貓妖貓。")
                self.assertEqual(result["transcript"], heard)
                self.assertEqual(bool(result["flags"]), flagged)
            self.assertEqual(spawn.call_args.kwargs["env"]["HF_HUB_OFFLINE"], "1")
            self.assertEqual(spawn.call_args.kwargs["env"]["CUDA_VISIBLE_DEVICES"], "")

    @patch.object(metrics, "_pcm", return_value=(b"mock", 24000, 1))
    async def test_worker_unavailable_timeout_and_cancellation(self, _pcm):
        with patch("asyncio.create_subprocess_exec", side_effect=FileNotFoundError):
            self.assertIsNone((await metrics.transcribe_clip(b"mock", "測試"))["transcript"])
        for failure in (TimeoutError, asyncio.CancelledError):
            worker = Mock(returncode=None, communicate=AsyncMock(side_effect=failure), wait=AsyncMock())
            with patch("asyncio.create_subprocess_exec", return_value=worker):
                if failure is TimeoutError:
                    self.assertIsNone((await metrics.transcribe_clip(b"mock", "測試"))["transcript"])
                else:
                    with self.assertRaises(asyncio.CancelledError):
                        await metrics.transcribe_clip(b"mock", "測試")
            worker.kill.assert_called_once()
            worker.wait.assert_awaited_once()
