"""Safety cases for the bounded acoustic turn timeline."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_speaker_turn import SpeakerTurnTracker


def replay(sequence, *, split_at=None):
    tracker = SpeakerTurnTracker(.01)
    runs, events = [], []
    for index, value in enumerate(sequence):
        sealed, changes = tracker.update(index, value)
        runs.extend(sealed)
        events.extend(changes)
    runs.extend(tracker.finish())
    return runs, events, tracker.counters


class SpeakerTurnTests(unittest.TestCase):
    def test_soft_successor_is_backfilled_without_overwriting_old_prefix(self):
        values = [(0.85, .05)] * 25 + [(.25, .42)] * 15 + [(.10, .88)] * 25
        runs, events, counts = replay(values)
        self.assertEqual(counts['confirmed'], 1)
        self.assertTrue(any(e['kind'] == 'confirmed' and e['sample_start'] == 25 * 160 for e in events))
        self.assertTrue(any(r['speaker_ids'] == ['speaker_1'] and r['sample_end'] <= 25 * 160 for r in runs))
        self.assertTrue(any(r['speaker_ids'] == ['speaker_2'] and r['sample_start'] <= 25 * 160 for r in runs))
        self.assertEqual(sum(r['sample_end'] - r['sample_start'] for r in runs), len(values) * 160)

    def test_short_successor_then_old_speaker_does_not_invent_turn(self):
        values = [(0.9, .1)] * 20 + [(.20, .43)] * 10 + [(0.9, .1)] * 20
        runs, events, counts = replay(values)
        self.assertEqual(counts['confirmed'], 0)
        self.assertFalse(any(r['speaker_ids'] == ['speaker_2'] for r in runs))
        self.assertTrue(any(r['speaker_status'] == 'unknown' for r in runs))

    def test_confirmed_speaker_uses_off_threshold_hysteresis(self):
        values = [(0.9, .1)] * 20 + [(.43, .1)] * 20 + [(.1, .43)] * 5
        runs, _, counts = replay(values)
        self.assertEqual(counts['confirmed'], 0)
        self.assertTrue(any(r['speaker_ids'] == ['speaker_1'] and
                            r['sample_start'] <= 20 * 160 and
                            r['sample_end'] >= 40 * 160 for r in runs))
        self.assertFalse(any(r['speaker_ids'] == ['speaker_2'] for r in runs))

    def test_competing_soft_channels_do_not_backfill_a_new_person(self):
        values = [(0.9, .1)] * 20 + [(.40, .43)] * 15 + [(.9, .1)] * 20
        runs, events, counts = replay(values)
        self.assertEqual(counts['confirmed'], 0)
        self.assertFalse(any(e['kind'] == 'candidate' for e in events))
        self.assertTrue(any(r['speaker_status'] == 'unknown' for r in runs))

    def test_overlap_and_gap_are_not_assigned_to_previous_person(self):
        tracker = SpeakerTurnTracker(.01)
        runs = []
        for i in range(25):
            part, _ = tracker.update(i, (.9, .1))
            runs.extend(part)
        for i in range(25, 35):
            part, _ = tracker.update(i, (.8, .8))
            runs.extend(part)
        part, events = tracker.update(40, (.1, .9))
        runs.extend(part)
        runs.extend(tracker.finish())
        self.assertTrue(any(r['speaker_status'] == 'overlap' for r in runs))
        self.assertTrue(any(e['kind'] == 'gap' for e in events))
        self.assertEqual(tracker.counters['gaps'], 1)

    def test_replay_is_deterministic_and_memory_is_bounded(self):
        values = [(0.9, .1)] * 1000 + [(.1, .9)] * 1000
        first = replay(values)
        self.assertEqual(first, replay(values))
        tracker = SpeakerTurnTracker(.01)
        for i, value in enumerate(values):
            tracker.update(i, value)
            self.assertLessEqual(len(tracker.frames), 252)


if __name__ == '__main__':
    unittest.main()
