"""Synthetic boundary and context cases for the L38 shadow experiment."""

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from live_readable_sliding import _adaptive_lookahead, plan_adaptive_windows, project_sliding, turns


def block(index, text, speaker, start):
    return {"block_id": f"block_{index:04d}",
            "source_refs": [{"session_id": "s", "segment_id": "a", "span_index": index}],
            "capture_index": 1, "start_ms": start, "end_ms": start + 100,
            "speaker_status": "assigned" if speaker else "unknown",
            "speaker_ids": [speaker] if speaker else [], "text": text}


class SlidingTests(unittest.TestCase):
    def test_window_sees_committed_past_and_rule_future(self):
        blocks = [block(0, "前文", "speaker_1", 0),
                  block(1, "接话", None, 100),
                  block(2, "后文", "speaker_2", 200),
                  block(3, "继续", "speaker_2", 300)]
        prompts = []

        def choose(item):
            prompts.append(item["prompt"])
            if item["ids"] == ["0", "1"]:
                return {"choices": {"0": "INDEPENDENT", "1": "JOIN_RIGHT"}}
            return {"choices": {"2": "INDEPENDENT", "3": "INDEPENDENT"}}

        parts, metrics = project_sliding(blocks, choose, size=2, lookahead=2)
        self.assertEqual(metrics["window_calls"], 2)
        self.assertEqual(metrics["window_failures"], 0)
        self.assertEqual(metrics["preview_speaker_changes"], 1)
        self.assertIn("future_rule_turns", prompts[0])
        self.assertIn("past_committed_turns", prompts[1])
        self.assertIn('"speaker_id":"speaker_2"', prompts[1])
        self.assertEqual([p["speaker_id"] for p in parts],
                         ["speaker_1", "speaker_2", "speaker_2", "speaker_2"])
        self.assertEqual(len(turns(parts)), 2)
        self.assertEqual("".join(p["text"] for p in parts), "前文接话后文继续")

    def test_invalid_window_output_keeps_rule_candidate(self):
        blocks = [block(0, "前文", "speaker_1", 0),
                  block(1, "接话", None, 100),
                  block(2, "后文", "speaker_2", 200)]
        parts, metrics = project_sliding(
            blocks, lambda _: {"choices": {"0": "ABSTAIN"}}, size=2)
        self.assertEqual(metrics["window_failures"], 2)
        self.assertEqual(parts[0]["speaker_id"], "speaker_1")
        self.assertEqual(parts[1]["review_state"], "pending")

    def test_overlap_and_short_reply_are_not_silently_absorbed(self):
        blocks = [block(0, "前文", "speaker_1", 0),
                  block(1, "是的，", None, 100),
                  block(2, "长重叠", None, 200),
                  block(3, "后文", "speaker_2", 300)]
        blocks[2]["speaker_status"] = "overlap"
        blocks[2]["speaker_ids"] = ["speaker_1", "speaker_2"]
        def choose(item):
            return {"choices": {key: "JOIN_RIGHT" for key in item["ids"]}}
        parts, _ = project_sliding(blocks, choose, size=4)
        self.assertEqual(parts[1]["assignment_basis"], "fallback_text_only_provisional")
        self.assertEqual(parts[2]["assignment_basis"], "fallback_text_only_provisional")
        self.assertEqual(parts[1]["review_state"], "pending")
        self.assertEqual(parts[2]["review_state"], "pending")
        self.assertTrue(any(r["text"] == "是的，" for r in turns(parts)))

    def test_adaptive_window_grows_past_tiny_eight_block_slice(self):
        blocks = [block(i, "字", "speaker_1", i * 100) for i in range(8)]
        blocks += [block(8, "这是后续完整发言，提供足够的语义上下文供模型判断。" * 4,
                         "speaker_1", 800)]
        ranges = plan_adaptive_windows(blocks, min_chars=60, target_chars=90,
                                        max_chars=180, max_blocks=16)
        self.assertEqual(ranges, [(0, 9)])
        self.assertGreater(sum(len(b["text"]) for b in blocks[:9]), 60)

    def test_adaptive_caps_and_low_context_abstention(self):
        blocks = [block(i, "字", "speaker_1", i * 100) for i in range(24)]
        ranges = plan_adaptive_windows(blocks, max_blocks=20)
        self.assertEqual(ranges, [(0, 20), (20, 24)])
        calls = []
        def choose(item):
            calls.append(item)
            return {"choices": {key: "JOIN_LEFT" for key in item["ids"]}}
        _, metrics = project_sliding(blocks, choose, adaptive=True, max_blocks=20)
        self.assertEqual(metrics["context_skips"], 2)
        self.assertEqual(metrics["window_calls"], 0)
        self.assertEqual(calls, [])

    def test_adaptive_never_crosses_capture_boundary(self):
        blocks = [block(0, "第一段", "speaker_1", 0),
                  block(1, "第二段", "speaker_1", 100)]
        blocks[1]["capture_index"] = 2
        self.assertEqual(plan_adaptive_windows(blocks), [(0, 1), (1, 2)])
        self.assertEqual(_adaptive_lookahead(blocks, 1), 0)

    def test_focused_window_asks_only_uncertain_blocks(self):
        blocks = [block(0, "这是已经确定人物的长发言。" * 5, "speaker_1", 0),
                  block(1, "接话", None, 100),
                  block(2, "确定人物继续说。" * 5, "speaker_2", 200)]
        asked = []
        def choose(item):
            asked.append(item)
            return {"choices": {"1": "JOIN_RIGHT"}}
        parts, metrics = project_sliding(
            blocks, choose, adaptive=True, focused_targets=True,
            min_chars=20, target_chars=30, max_chars=220,
            min_context_chars=1)
        self.assertEqual(metrics["target_blocks"], 1)
        self.assertEqual(metrics["window_calls"], 1)
        self.assertEqual([item["ids"] for item in asked], [["1"]])
        self.assertEqual(parts[0]["speaker_id"], "speaker_1")
        self.assertEqual(parts[1]["speaker_id"], "speaker_2")
        self.assertEqual(parts[2]["speaker_id"], "speaker_2")


if __name__ == "__main__":
    unittest.main()
