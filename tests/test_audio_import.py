import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from timely_record import DemoError, ff, normalize


class AudioImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_dir = tempfile.TemporaryDirectory()
        cls.source = Path(cls.fixture_dir.name) / "source.wav"
        subprocess.run([str(ff("ffmpeg")), "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                        "-ar", "16000", "-ac", "1", "-y", str(cls.source)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.fixture_dir.cleanup()

    def test_audio_containers_decode_and_keep_duration(self):
        formats = {
            "m4a": ["-c:a", "aac"],
            "wav": ["-c:a", "pcm_s16le"],
            "mp3": ["-c:a", "libmp3lame"],
            "flac": ["-c:a", "flac"],
            "ogg": ["-c:a", "libopus"],
        }
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            for ext, codec in formats.items():
                with self.subTest(format=ext):
                    inp = base / f"clip.{ext}"
                    subprocess.run([str(ff("ffmpeg")), "-hide_banner", "-loglevel", "error", "-i", str(self.source),
                                    "-t", "2", "-ac", "1", *codec, "-y", str(inp)], check=True)
                    run = base / ext
                    run.mkdir()
                    meta = normalize(inp, run)
                    self.assertTrue(1700 < meta["duration_ms"] < 2300)
                    self.assertTrue((run / "canonical.wav").is_file())

    def test_video_track_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            video = base / "with_video.mp4"
            subprocess.run([str(ff("ffmpeg")), "-hide_banner", "-loglevel", "error",
                            "-f", "lavfi", "-i", "color=c=black:s=16x16:r=1:d=1",
                            "-i", str(self.source), "-t", "1", "-c:v", "mpeg4", "-c:a", "aac",
                            "-y", str(video)], check=True)
            run = base / "run"
            run.mkdir()
            with self.assertRaises(DemoError) as ctx:
                normalize(video, run)
            self.assertEqual(ctx.exception.code, "INPUT_VIDEO_STREAM")


if __name__ == "__main__":
    unittest.main()
