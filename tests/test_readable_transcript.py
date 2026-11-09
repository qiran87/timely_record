import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from readable_transcript import build_turns, display_text


def segment(n, start, end, text, status="assigned", speakers=None):
    if speakers is None:
        speakers = ["speaker_1"] if status == "assigned" else []
    return {"id": f"seg_{n:04d}", "start_ms": start, "end_ms": end,
            "text": text, "speaker_status": status, "speaker_ids": speakers, "flags": []}


class ReadableTranscriptTests(unittest.TestCase):
    def test_contiguous_same_speaker_merges_without_losing_sources(self):
        source = [segment(1, 0, 1000, "我们讨论"), segment(2, 1300, 2300, "了方案。")]
        turns = build_turns(source)
        self.assertEqual(len(turns), 1)
        self.assertEqual((turns[0]["start_ms"], turns[0]["end_ms"]), (0, 2300))
        self.assertEqual([x["id"] for x in turns[0]["sources"]], ["seg_0001", "seg_0002"])
        self.assertEqual(display_text(turns[0]["sources"]), "我们讨论了方案。")

    def test_unknown_overlap_and_speaker_change_break_turns(self):
        source = [segment(1, 0, 1000, "A"),
                  segment(2, 1050, 1150, "嗯", "unknown"),
                  segment(3, 1200, 1800, "B"),
                  segment(4, 1500, 1900, "对", "overlap", ["speaker_1", "speaker_2"]),
                  segment(5, 2000, 2600, "C", "assigned", ["speaker_2"])]
        turns = build_turns(source)
        self.assertEqual(len(turns), len(source))
        self.assertEqual([x["id"] for t in turns for x in t["sources"]], [x["id"] for x in source])
        self.assertEqual(turns[3]["speaker_status"], "overlap")

    def test_gap_overlap_span_and_length_caps_are_respected(self):
        source = [segment(1, 0, 1000, "a"), segment(2, 2600, 3500, "b"),
                  segment(3, 3400, 4500, "c"), segment(4, 4600, 35000, "d"),
                  segment(5, 35100, 36000, "x" * 300), segment(6, 36100, 37000, "z")]
        turns = build_turns(source)
        self.assertEqual(len(turns), len(source))

    def test_english_word_boundary_gets_display_space(self):
        source = [segment(1, 0, 1000, "We discussed"), segment(2, 1000, 2000, "the design.")]
        self.assertEqual(display_text(source), "We discussed the design.")


if __name__ == "__main__":
    unittest.main()
