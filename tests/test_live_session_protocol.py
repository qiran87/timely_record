import io
import struct
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from live_session import (AUDIO_META, HEADER, LiveSessionError, StatefulResampler,
                          nemo_library, read_frame, safe_run_path)
from live_algorithm import CanonicalFrameClock


class LiveSessionProtocolTests(unittest.TestCase):
    def test_nemo_c_library_uses_packaged_windows_sibling_or_mac_lib_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            win = root / 'windows' / 'nemo-speech.exe'
            win.parent.mkdir(); win.touch()
            sibling = win.parent / 'nemo_speech_asr_c.dll'; sibling.touch()
            self.assertEqual(nemo_library({'speaker_runner_command': [str(win)]}), sibling)
            mac = root / 'mac' / 'bin' / 'nemo-speech'
            mac.parent.mkdir(parents=True); mac.touch()
            lib = mac.parent.parent / 'lib'; lib.mkdir()
            dylib = lib / 'libnemo_speech_asr_c.1.dylib'; dylib.touch()
            self.assertEqual(nemo_library({'speaker_runner_command': [str(mac)]}), dylib)

    def test_framing_rejects_oversize_and_truncated_payload(self):
        self.assertIsNone(read_frame(io.BytesIO()))
        header = HEADER.pack(b"TRL1", 1, 2, 0, AUDIO_META.size + 400)
        with self.assertRaises(LiveSessionError):
            read_frame(io.BytesIO(header + b"short"))
        with self.assertRaises(LiveSessionError):
            read_frame(io.BytesIO(HEADER.pack(b"TRL1", 1, 2, 0, 100_000)))

    def test_48k_to_16k_keeps_state_and_clock_across_100ms_frames(self):
        resampler = StatefulResampler()
        clock = CanonicalFrameClock()
        total = 0
        for seq in range(50):
            samples = np.zeros(4800, dtype=np.float32)
            output = resampler.convert(samples, 48000)
            start, end = clock.accept(seq, seq * 4800, 48000, len(samples), len(output))
            self.assertEqual(start, total)
            total = end
        self.assertLessEqual(abs(total - 80000), 1)

    def test_run_path_is_derived_from_uuid_and_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "data"
            root.mkdir()
            job, run = str(uuid.uuid4()), str(uuid.uuid4())
            self.assertEqual(safe_run_path(root, job, run), root / "runs" / job / run)
            with self.assertRaises(LiveSessionError):
                safe_run_path(root, "../../escape", run)
            (root / "runs").symlink_to(Path(directory), target_is_directory=True)
            with self.assertRaises(LiveSessionError):
                safe_run_path(root, job, run)


if __name__ == "__main__":
    unittest.main()
