import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

import numpy as np

from src import live_probe
from src.live_probe import speech_detected


class _Vad:
    def __init__(self, state):
        self.state = state

    def is_speech_detected(self):
        return self.state


class LiveProbeContractTest(unittest.TestCase):
    def test_vad_state_must_call_binding_method(self):
        self.assertTrue(speech_detected(_Vad(True)))
        self.assertFalse(speech_detected(_Vad(False)))
        with self.assertRaises(RuntimeError):
            speech_detected(_Vad("false"))

    def test_pcm_overload_stops_capture_and_keeps_gap_diagnostic(self):
        class FakeASR:
            def __init__(self, *_):
                pass

            def close(self):
                pass

        class FakeNemo:
            copy_bytes = 0

            def __init__(self, *_):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

        def produce(audio, seconds, ffmpeg, out, stop, errors, holder, loop_source):
            out.put((0, 0, 16000, np.zeros(17 * 16000 + 1, dtype=np.float32)))

        with tempfile.TemporaryDirectory() as folder:
            dummy = Path(folder) / "dummy.m4a"
            dummy.write_bytes(b"test")
            with patch.object(live_probe, "_vad", return_value=object()), \
                    patch.object(live_probe, "SenseVoiceFinal", FakeASR), \
                    patch.object(live_probe, "LiveNemotron", FakeNemo), \
                    patch.object(live_probe, "_producer", produce):
                report = live_probe.run_probe(dummy, 1, "A", ffmpeg=dummy, nemo_library=dummy)
        self.assertEqual(report["status"], "failed")
        self.assertIn("LIVE_OVERLOADED", report["error"])
        self.assertEqual(report["events"][-1]["kind"], "gap")
        self.assertEqual(report["events"][-1]["last_confirmed_sample"], 0)


if __name__ == "__main__":
    unittest.main()
