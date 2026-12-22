import asyncio
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from engines import video_frames


class VideoFrameTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_non_video_before_starting_tools(self):
        with self.assertRaisesRegex(ValueError, r"MP4"):
            await video_frames.probe_duration(b"#EXTM3U\nhttps://example.invalid/clip")

    async def test_subprocess_output_and_time_are_bounded(self):
        with self.assertRaisesRegex(ValueError, "超過安全限制"):
            await video_frames._run(
                sys.executable, ["-c", "print('x' * 5000)"], 3, 32,
            )
        with self.assertRaisesRegex(ValueError, "逾時"):
            await video_frames._run(
                sys.executable, ["-c", "import time; time.sleep(5)"], 0.1, 32,
            )

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    async def test_probes_and_samples_mp4_without_faststart(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "clip.mp4"
            await asyncio.to_thread(subprocess.run, [
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=4",
                "-c:v", "mpeg4", "-threads", "1", str(file),
            ], check=True, timeout=10)
            data = file.read_bytes()
        self.assertAlmostEqual(await video_frames.probe_duration(data), 4)
        frames = await video_frames.sample_video(data, max_frames=3, start=1.25, end=3.1)
        timestamps = [timestamp for timestamp, _ in frames]
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertGreaterEqual(len(timestamps), 2)
        self.assertLessEqual(len(timestamps), 3)
        self.assertTrue(all(1.25 <= timestamp < 3.1 for timestamp in timestamps))
        for timestamp in timestamps:
            self.assertAlmostEqual(timestamp * 10, round(timestamp * 10), places=4)
        for _, jpeg in frames:
            with Image.open(io.BytesIO(jpeg)) as image:
                self.assertEqual(image.format, "JPEG")
                image.verify()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    async def test_probes_and_samples_matroska_with_container_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "clip.mkv"
            await asyncio.to_thread(subprocess.run, [
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=1",
                "-c:v", "mpeg4", "-threads", "1", str(file),
            ], check=True, timeout=10)
            data = file.read_bytes()
        self.assertAlmostEqual(await video_frames.probe_duration(data), 1)
        self.assertTrue(await video_frames.sample_video(data, max_frames=2))

    def test_static_candidates_are_deduplicated(self):
        raw = bytes(video_frames._FRAME_BYTES) * 3
        frames = video_frames._choose_frames(raw, [0, 1, 2], 3, 0, 3)
        self.assertEqual([timestamp for timestamp, _ in frames], [0])

    def test_contact_sheet_orders_frames_and_caps_dimensions(self):
        source = []
        for timestamp, color in [(62.5, "red"), (1, "green"), (10, "blue")]:
            out = io.BytesIO()
            Image.new("RGB", (384, 216), color).save(out, format="JPEG")
            source.append((timestamp, out.getvalue()))
        sheets = video_frames.make_sheets(source, per_sheet=2)
        self.assertEqual(len(sheets), 2)
        with Image.open(io.BytesIO(sheets[0])) as image:
            self.assertEqual(image.size, (768, 240))
            red, green, blue = image.getpixel((20, 20))
            self.assertGreater(green, max(red, blue))
            red, green, blue = image.getpixel((404, 20))
            self.assertGreater(blue, max(red, green))
        sheet = video_frames.make_sheets(source * 4, per_sheet=12)[0]
        with Image.open(io.BytesIO(sheet)) as image:
            self.assertLessEqual(max(image.size), 1152)
