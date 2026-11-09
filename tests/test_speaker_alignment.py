import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from speaker_alignment import assign_speakers  # noqa: E402


def turn(start, end, speaker):
    return {"start_ms": start, "end_ms": end, "speaker_id": speaker}


class SpeakerAlignmentTests(unittest.TestCase):
    def test_sequential_speakers_are_not_simultaneous(self):
        ids, status, flags = assign_speakers(0, 4000,
                                             [turn(0, 2200, "speaker_1"),
                                              turn(2200, 4000, "speaker_2")])
        self.assertEqual((ids, status), ([], "unknown"))
        self.assertIn("multi_speaker_segment", flags)

    def test_short_incidental_overlap_does_not_mark_whole_span(self):
        ids, status, _ = assign_speakers(0, 4000,
                                          [turn(0, 2500, "speaker_1"),
                                           turn(2450, 4000, "speaker_2")])
        self.assertEqual((ids, status), ([], "unknown"))

    def test_material_overlap_is_represented(self):
        ids, status, _ = assign_speakers(0, 3000,
                                          [turn(0, 3000, "speaker_1"),
                                           turn(800, 2500, "speaker_2")])
        self.assertEqual((ids, status), (["speaker_1", "speaker_2"], "overlap"))


if __name__ == "__main__":
    unittest.main()
