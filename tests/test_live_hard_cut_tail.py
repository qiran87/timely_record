"""The hard eight-second cut must retain the part of an input frame after it."""
import struct
import sys
import unittest
import uuid
from collections import deque
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from live_algorithm import AlgorithmConfig, CanonicalFrameClock, LiveOverloaded, PcmWindow
from live_session import AUDIO_META, LiveSession, StatefulResampler


class ContinuousVad:
    def __init__(self):
        self.accepted = []
        self.resets = 0
        self.reset_at = 0

    def accept_waveform(self, samples):
        self.accepted.append(len(samples))

    def is_speech_detected(self):
        return True

    def empty(self):
        return True

    def reset(self):
        self.resets += 1
        self.reset_at = len(self.accepted)

    def flush(self):
        pass


class NullPreview:
    def __init__(self):
        self.accepted = []

    def push(self, samples):
        self.accepted.append(len(samples))
        return None


class NullNemo:
    def push(self, samples):
        pass


class JournalStub:
    seq = 0
    hash = "0" * 64

    def append(self, kind, payload):
        self.seq += 1
        return {"seq": self.seq, "entry_hash": self.hash}


class LiveHardCutTailTests(unittest.TestCase):
    def test_capacity_guard_releases_only_confirmed_context(self):
        session = LiveSession.__new__(LiveSession)
        session.pcm = PcmWindow(17 * 16000)
        session.pcm.append(0, np.arange(271000, dtype=np.float32))
        session.committed_end = 9 * 16000
        session.active_start = 10 * 16000
        session.pcm_guard_events = 0
        session.pcm_guard_released_samples = 0
        session.frames = deque()
        session.nemo = NullNemo()
        active = session.pcm.read(session.active_start, session.pcm.end)
        session._make_pcm_room(272600)
        self.assertEqual(session.pcm.start, 272600 - 17 * 16000)
        np.testing.assert_array_equal(session.pcm.read(session.active_start, session.pcm.end), active)
        session.pcm.append(271000, np.zeros(1600, dtype=np.float32))
        self.assertEqual(session.pcm_guard_events, 1)
        self.assertEqual(session.pcm_guard_released_samples, 272600 - 17 * 16000)

    def test_capacity_guard_never_evicts_unconfirmed_audio(self):
        session = LiveSession.__new__(LiveSession)
        session.pcm = PcmWindow(17 * 16000)
        session.pcm.append(0, np.ones(17 * 16000, dtype=np.float32))
        session.committed_end = 0
        session.active_start = 0
        with self.assertRaises(LiveOverloaded):
            session._make_pcm_room(17 * 16000 + 1600)
        self.assertEqual(session.pcm.start, 0)

    def check_frame_crossing(self, frame_sizes, reason):
        session = LiveSession.__new__(LiveSession)
        session.session_id = str(uuid.uuid4())
        session.request = {"remaining_capture_ms": 20000}
        session.config = AlgorithmConfig()
        session.started = True
        session.clock = CanonicalFrameClock()
        session.resampler = StatefulResampler()
        session.pcm = PcmWindow(session.config.pcm_limit_samples)
        session.vad = ContinuousVad()
        session.nemo = NullNemo()
        session.preview = NullPreview()
        session.journal = JournalStub()
        session.frames = deque()
        session.source_seq = 0
        session.committed_end = 0
        session.active_start = None
        session.preview_id = None
        session.preview_revision = 0
        session.last_preview = ""
        session.vad_epoch_start = 0
        session.last_nemo_poll = 0
        session._nemo_poll = lambda finish=False: None
        session._emit = lambda *args, **kwargs: None
        submitted = []

        def submit(start, end):
            submitted.append((start, end))
            session.source_seq += 1
            session.committed_end = end
            session.active_start = None
            session.preview_id = None
            session.pcm.release_before(max(session.pcm.start, end - 8000))

        session._submit = submit
        source_start = 0
        for sequence, count in enumerate(frame_sizes):
            frame = np.ones(count, dtype='<f4') * 0.1
            payload = AUDIO_META.pack(uuid.UUID(session.session_id).bytes, sequence,
                                      source_start, 16000, 1, 1, len(frame)) + frame.tobytes()
            session.audio(payload)
            source_start += count
        session.stop({"session_id": session.session_id, "reason_code": reason})

        self.assertEqual(submitted, [(0, 128000), (128000, source_start)])
        self.assertEqual(session.vad_epoch_start, 128000)
        self.assertEqual(sum(session.vad.accepted[session.vad.reset_at:]), source_start - 128000)
        self.assertEqual(session.committed_end, session.clock.next_canonical)

    def test_frame_crossing_hard_cut_is_submitted_on_immediate_stop(self):
        for frames, reason in (
            ([2720] * 48, "USER_FINISHED"),
            ([800] + [1600] * 81, "USER_PAUSED"),
            ([1600] + [3200] * 40, "USER_FINISHED"),
        ):
            with self.subTest(frame_sizes=frames[:2], reason=reason):
                self.check_frame_crossing(frames, reason)


if __name__ == "__main__":
    unittest.main()
