"""Product probe must work without models and without producing a run."""
import json
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from timely_record import ff


class ProductProbeTests(unittest.TestCase):
    def test_short_audio_and_rejected_input_do_not_create_a_run(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            audio = base / "sample.wav"
            with wave.open(str(audio), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(b"\x00\x00" * 16000)
            runtime = base / "runtime.json"
            runtime.write_text(json.dumps({"schema_version": "runtime_manifest.v1",
                                           "protocol_major": 1, "ffprobe_path": str(ff("ffprobe"))}))
            command = [sys.executable, str(ROOT / "src/timely_record.py"), "--probe-input-json",
                       "--input", str(audio), "--runtime-manifest", str(runtime)]
            completed = subprocess.run(command, capture_output=True, text=True, check=True)
            self.assertEqual(len(completed.stdout.splitlines()), 1)
            result = json.loads(completed.stdout)
            self.assertEqual(result["schema_version"], "probe_input.v1")
            self.assertTrue(result["accepted"])
            self.assertEqual(result["duration_ms"], 1000)
            self.assertGreater(result["estimated_work_bytes"], result["size_bytes"])
            audio.unlink()
            rejected = subprocess.run(command, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(rejected.stdout)["reason_code"], "INPUT_INVALID")
            self.assertEqual({path.name for path in base.iterdir()}, {"runtime.json"})

    def test_bad_protocol_is_command_error(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory) / "runtime.json"
            runtime.write_text(json.dumps({"schema_version": "runtime_manifest.v9", "protocol_major": 9}))
            completed = subprocess.run([sys.executable, str(ROOT / "src/timely_record.py"),
                                        "--probe-input-json", "--input", str(runtime),
                                        "--runtime-manifest", str(runtime)], capture_output=True, text=True)
            self.assertEqual(completed.returncode, 2)
            self.assertEqual(completed.stdout, "")
            self.assertIn("RUNTIME_MANIFEST_INVALID", completed.stderr)


if __name__ == "__main__":
    unittest.main()
