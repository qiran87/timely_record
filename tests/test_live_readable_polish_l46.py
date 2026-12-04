"""L46 model-led shadow: semantic content is never post-filtered."""

import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_readable_polish_l45_units import split_rows
from live_readable_polish_l45_model import build_prompt as l45_build_prompt
from live_readable_polish_l46_model import build_prompt
from live_readable_polish_l46_model_first import (project_model_first,
                                                  validate_window_proposals)


def row(number: int, text: str, *, protected=False) -> dict:
    return {"turn_id": f"turn_{number:04d}", "capture_index": 1,
            "speaker_id": f"speaker_{number}", "start_ms": number * 1000,
            "end_ms": number * 1000 + 500, "text": text,
            "parts": [{"text": text, "protected_reply": protected}]}


class ModelFirstTests(unittest.TestCase):
    def test_prompt_is_exact_l45_prompt_for_single_variable_comparison(self):
        rows = split_rows([row(1, "第二呢就计划计划继续。")])
        prompt = build_prompt(rows, rows, 0, 1, [], [])
        self.assertEqual(prompt, l45_build_prompt(rows, rows, 0, 1, [], []))
        for rule in ("错误断句", "同一次改写中综合处理标点和文字", "独立回应",
                     "金额、期数、责任、承诺、否定或肯定"):
            self.assertIn(rule, prompt)

    def test_model_text_is_projected_even_when_meaning_guard_would_reject(self):
        rows = [row(1, "甲方不会同意。"), row(2, "是的", protected=True)]
        units = split_rows(rows)
        source = SimpleNamespace(rows=rows, manifest={"run_id": "r1"},
                                 hashes={"manifest": "h1"})
        audit = {"source_run_id": "r1", "source_hashes": source.hashes,
                 "unit_map": [{"turn_id": u["turn_id"],
                               "source_turn_id": u["source_turn_id"],
                               "source_start": u["source_start"],
                               "source_end": u["source_end"]} for u in units],
                 "sentence_units": len(units),
                 "turns": [{"turn_id": r["turn_id"], "original_text": r["text"]} for r in rows],
                 "windows": [{"index": 0, "start": 0, "end": len(units),
                              "status": "completed", "proposed": 2,
                              "model_seconds": 1.0, "prompt_sha256": "prompt_hash"}],
                 "raw_model_revisions": [
                     {"turn_id": units[0]["turn_id"], "rewritten_text": "甲方会同意。"},
                     {"turn_id": units[1]["turn_id"], "rewritten_text": "不是"}],
                 "proposed_rows": 2, "model_sha256": "m", "prompt_version": "p",
                 "model_loads": 1, "model_calls": 1, "wall_seconds": 1.5}
        candidate, result = project_model_first(source, audit)
        self.assertEqual([r["text"] for r in candidate], ["甲方会同意。", "不是"])
        self.assertEqual(result["changed_units"], 2)
        self.assertEqual(result["changed_rows"], 2)
        self.assertEqual(result["windows"][0]["prompt_sha256"], "prompt_hash")
        self.assertEqual(len(result["raw_model_revisions"]), 2)
        self.assertEqual(candidate[0]["speaker_id"], rows[0]["speaker_id"])
        self.assertEqual(candidate[1]["start_ms"], rows[1]["start_ms"])

    def test_only_protocol_and_source_identity_fail(self):
        units = split_rows([row(1, "原文已经清楚。")])
        with self.assertRaisesRegex(ValueError, "out-of-window"):
            validate_window_proposals(
                [{"turn_id": "turn_9999:u00", "rewritten_text": "另一个人的话"}],
                units, 0, 1)
        with self.assertRaisesRegex(ValueError, "duplicated"):
            validate_window_proposals([
                {"turn_id": units[0]["turn_id"], "rewritten_text": "改写一"},
                {"turn_id": units[0]["turn_id"], "rewritten_text": "改写二"}], units, 0, 1)


if __name__ == "__main__":
    unittest.main()
