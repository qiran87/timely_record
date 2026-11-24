"""Synthetic safety cases for the optional L37 shadow projection."""

import sys
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from live_readable_l37 import NoPreviewSpeaker, project, render, turns


def block(number, text, status, ids, start):
    return {"block_id": f"block_{number:04d}", "source_refs": [{"session_id": "s",
            "segment_id": "seg", "span_index": number}], "capture_index": 1,
            "start_ms": start, "end_ms": start + 100, "speaker_status": status,
            "speaker_ids": ids, "text": text}


class L37ShadowTests(unittest.TestCase):
    def test_no_source_speaker_does_not_invent_a_person(self):
        with self.assertRaises(NoPreviewSpeaker):
            project([block(1, "没有确认人物", "unknown", [], 0)])

    def test_narrow_fragment_and_protected_reply(self):
        blocks = [block(1, "工", "assigned", ["speaker_1"], 0),
                  block(2, "程", "unknown", [], 100),
                  block(3, "继续", "assigned", ["speaker_1"], 200),
                  block(4, "是的，", "unknown", [], 300),
                  block(5, "下项", "assigned", ["speaker_2"], 400)]
        parts, metrics = project(blocks)
        self.assertEqual(parts[1]["assignment_basis"], "narrow_same_speaker_rule")
        self.assertEqual(parts[3]["assignment_basis"], "fallback_text_only_provisional")
        self.assertTrue(parts[3]["protected_reply"])
        self.assertEqual(metrics["semantic_batches"], 0)
        rows = turns(parts)
        self.assertEqual("".join(r["text"] for r in rows), "工程继续是的，下项")
        self.assertTrue(any("是的，" == r["text"] for r in rows))
        self.assertEqual(len(render(rows).splitlines()) - 2, len(rows))

    def test_different_speakers_and_overlap_abstain(self):
        blocks = [block(1, "工", "assigned", ["speaker_1"], 0),
                  block(2, "程", "unknown", [], 100),
                  block(3, "下一项", "assigned", ["speaker_2"], 200),
                  block(4, "同时说话", "overlap", ["speaker_1", "speaker_2"], 300)]
        parts, _ = project(blocks)
        self.assertNotEqual(parts[1]["assignment_basis"], "narrow_same_speaker_rule")
        self.assertEqual(parts[3]["assignment_basis"], "fallback_text_only_provisional")
        self.assertEqual(parts[3]["review_state"], "pending")
        self.assertEqual(parts[0]["speaker_id"], "speaker_1")
        self.assertEqual(parts[2]["speaker_id"], "speaker_2")

    def test_model_relation_is_only_a_provisional_text_choice(self):
        blocks = [block(1, "工", "assigned", ["speaker_1"], 0),
                  block(2, "程", "unknown", [], 100),
                  block(3, "下项", "assigned", ["speaker_2"], 200),
                  block(4, "两人一起", "overlap", ["speaker_1", "speaker_2"], 300)]
        with patch("live_readable_l37.choose_relations",
                   return_value={"choices": {"1": "JOIN_RIGHT"}, "wall_seconds": 0.1}):
            parts, _ = project(blocks, runner=Path("runner"), model=Path("model"))
        self.assertEqual(parts[1]["speaker_id"], "speaker_2")
        self.assertEqual(parts[1]["review_state"], "pending")
        self.assertEqual(parts[2]["speaker_id"], "speaker_2")
        self.assertEqual(parts[2]["assignment_basis"], "source_assigned")
        self.assertEqual(parts[3]["assignment_basis"], "fallback_text_only_provisional")

    def test_model_timeout_falls_back_to_pending_review(self):
        blocks = [block(1, "前文", "assigned", ["speaker_1"], 0),
                  block(2, "继续说", "unknown", [], 100),
                  block(3, "后文", "assigned", ["speaker_2"], 200)]
        with patch("live_readable_l37.choose_relations",
                   side_effect=subprocess.TimeoutExpired("runner", 45)):
            parts, metrics = project(blocks, runner=Path("runner"), model=Path("model"))
        self.assertEqual(metrics["semantic_failures"], 1)
        self.assertEqual(parts[1]["review_state"], "pending")
        self.assertEqual(parts[1]["assignment_basis"], "fallback_text_only_provisional")


if __name__ == "__main__":
    unittest.main()
