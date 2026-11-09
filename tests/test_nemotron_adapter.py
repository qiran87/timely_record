"""Pinned NeMo-Speech.cpp JSON conversion and bounded native invocation."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from nemotron_diarization import NemotronError, parse_nemo_segments, run_nemotron
from timely_record import model_paths


class NemotronAdapterTests(unittest.TestCase):
    def test_preserves_overlap_and_arrival_order_ids(self):
        turns = parse_nemo_segments({"segments": [
            {"start": 1.1, "end": 2.0, "speaker": 2},
            {"start": 0.5, "end": 1.8, "speaker": 1},
        ]}, 3000)
        self.assertEqual(turns, [
            {"start_ms": 500, "end_ms": 1800, "speaker_id": "speaker_1"},
            {"start_ms": 1100, "end_ms": 2000, "speaker_id": "speaker_2"},
        ])
        self.assertEqual(parse_nemo_segments({"segments": []}, 3000), [])

    def test_invalid_intervals_are_rejected_not_silently_clamped(self):
        for segment in ({"start": -1, "end": 1, "speaker": 1},
                        {"start": 1, "end": 1, "speaker": 1},
                        {"start": 1, "end": 5, "speaker": 1},
                        {"start": 0, "end": 1, "speaker": 9},
                        {"start": 0, "end": 1, "speaker": True}):
            with self.subTest(segment=segment), self.assertRaises(NemotronError):
                parse_nemo_segments({"segments": [segment]}, 3000)

    @unittest.skipIf(os.name == "nt", "POSIX test runner fixture")
    def test_invocation_uses_local_model_and_structured_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner = root / "nemo-speech"
            runner.write_text("""#!/bin/sh
test "$1" = diarize && test "$3" = --model && test "$5" = --device || exit 7
test "$6" = cpu && test "$7" = --preset && test "$8" = v3-offline || exit 8
test "$9" = --format && test "${10}" = json && test "${11}" = --output || exit 9
printf '%s' '{"segments":[{"start":0.2,"end":1.0,"speaker":1}]}' > "${12}"
""")
            runner.chmod(0o700)
            model = root / "model.gguf"
            model.write_bytes(b"test model")
            run = root / "run"
            run.mkdir()
            (run / "canonical.wav").write_bytes(b"test audio")
            result = run_nemotron(run, runner, model, 1500)
            self.assertEqual(result["speaker_count"], 1)
            self.assertEqual(result["turns"][0]["speaker_id"], "speaker_1")
            self.assertEqual(result["adapter"], "nemo_speech_cpp_nemotron3_q8")

    def test_config_points_to_new_adapter_only(self):
        configs = json.loads((ROOT / "config/models.lock.json").read_text())["configs"]
        config = configs["desktop-sensevoice-aligned-nemotron3-qwen4-v1"]
        self.assertEqual(config["diarization"], "nemotron3")
        paths = model_paths(config)
        self.assertIn("speaker_model", paths)
        self.assertNotIn("pyannote", paths)
        self.assertNotIn("segmentation", paths)
        self.assertNotIn("embedding", paths)


if __name__ == "__main__":
    unittest.main()
