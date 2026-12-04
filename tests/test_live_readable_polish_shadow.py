"""Synthetic safety and planning checks for the optional L42 shadow stage."""

import sys
from pathlib import Path
import json
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_readable_polish_shadow import (accept_edits, apply_edits, compile_anchor_edits,
                                         file_hash, load_source, plan_windows, repeat_options)
from live_readable_l37 import render


def row(number: int, text: str, *, speaker: str = "speaker_1", start: int = 0,
        capture: int = 1, protected: bool = False) -> dict:
    return {"turn_id": f"turn_{number:04d}", "capture_index": capture,
            "start_ms": start, "end_ms": start + 1000, "speaker_id": speaker,
            "text": text, "parts": [{"text": text, "review_state": "verified_source",
                                    "protected_reply": protected}]}


def edit(turn: str, before: str, after: str, kind: str, start: int = 0) -> dict:
    return {"turn_id": turn, "start": start, "end": start + len(before),
            "before": before, "after": after, "type": kind}


class TestPolishSafety(unittest.TestCase):
    def test_target_only_and_source_coordinates(self):
        rows = [row(1, "我们看。下一项"), row(2, "是的", speaker="speaker_2", start=1000)]
        proposals = {"edits": [edit("turn_0001", "。", "，", "PUNCT", 3),
                               edit("turn_0002", "是的", "", "DISFLUENCY"),
                               edit("turn_0001", "错字", "词语", "HOMOPHONE")]}
        accepted, rejected = accept_edits(proposals, rows, 0, 1)
        self.assertEqual(len(accepted), 1)
        self.assertEqual({r["reason"] for r in rejected},
                         {"outside_target", "source_coordinate_mismatch"})
        self.assertEqual(apply_edits(rows, accepted)[0]["text"], "我们看，下一项")

    def test_protected_content_and_reply(self):
        rows = [row(1, "不是一期。", protected=True)]
        accepted, rejected = accept_edits({"edits": [
            edit("turn_0001", "？", "。", "PUNCT", 4),
            edit("turn_0001", "不是", "是的", "HOMOPHONE")]}, rows, 0, 1)
        self.assertEqual(accepted, [])
        self.assertEqual(len(rejected), 2)

    def test_repeat_only_adjacent_and_not_affirmation(self):
        rows = [row(1, "方案方案继续"), row(2, "对对对", start=1000)]
        accepted, rejected = accept_edits({"edits": [
            edit("turn_0001", "方案", "", "DISFLUENCY"),
            edit("turn_0002", "对", "", "DISFLUENCY")]}, rows, 0, 2)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(apply_edits(rows, accepted)[0]["text"], "方案继续")

    def test_short_anchor_compiles_local_punctuation_and_repetition(self):
        rows = [row(1, "好。第二项，计划计划继续")]
        compiled, rejected = compile_anchor_edits({"edits": [
            {"turn_id": "turn_0001", "before": "好。第二", "after": "好，第二"},
            {"turn_id": "turn_0001", "before": "计划计划", "after": "计划"}]}, rows, 0, 1)
        self.assertEqual(rejected, [])
        accepted, rejected = accept_edits(compiled, rows, 0, 1)
        self.assertEqual(rejected, [])
        self.assertEqual(apply_edits(rows, accepted)[0]["text"], "好，第二项，计划继续")

    def test_ambiguous_or_whole_row_anchor_is_rejected(self):
        rows = [row(1, "还是还是继续，还是再看")]
        _, rejected = compile_anchor_edits({"edits": [
            {"turn_id": "turn_0001", "before": "还是", "after": "还"},
            {"turn_id": "turn_0001", "before": "这是没有出现在原文中的一整段话", "after": "猜测"}]}, rows, 0, 1)
        self.assertEqual(len(rejected), 2)

    def test_window_constrains_text_and_capture(self):
        rows = [row(i, "短句" * 10, start=(i - 1) * 1000) for i in range(1, 9)]
        rows[-1]["capture_index"] = 2
        windows = plan_windows(rows, target=60, max_chars=80, max_rows=6)
        self.assertEqual([i for a, b in windows for i in range(a, b)], list(range(8)))
        self.assertEqual(windows[-1], (7, 8))

    def test_repeat_options_preserve_affirmations(self):
        rows = [row(1, "计划计划然后然后继续"),
                row(2, "对对对", speaker="speaker_2", start=1000, protected=True)]
        options = repeat_options(rows, 0, 2)
        self.assertEqual([o["before"] for o in options], ["计划", "然后"])
        accepted, rejected = accept_edits({"edits": [edit for option in options
                                                     for edit in option["edits"]]}, rows, 0, 2)
        self.assertEqual(rejected, [])
        self.assertEqual(apply_edits(rows, accepted)[0]["text"], "计划然后继续")
        self.assertEqual(apply_edits(rows, accepted)[1]["text"], "对对对")

    def test_adjacent_double_stutters_are_one_complete_choice(self):
        rows = [row(1, "在两两个个方案里讨论")]
        options = repeat_options(rows, 0, 1)
        self.assertEqual([(o["before"], o["after"]) for o in options], [("两两个个", "两个")])
        accepted, rejected = accept_edits({"edits": options[0]["edits"]}, rows, 0, 1)
        self.assertEqual(rejected, [])
        self.assertEqual(apply_edits(rows, accepted)[0]["text"], "在两个方案里讨论")

    def test_formal_source_hash_and_render_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run, output = root / "run", root / "output"
            run.mkdir()
            output.mkdir()
            rows = [row(1, "我们看下一项。")]
            (run / "readable_turns.v1.json").write_text(
                json.dumps({"schema_version": "readable_turns.v1", "turns": rows}), encoding="utf-8")
            (output / "meeting_readable_transcript.md").write_text(render(rows), encoding="utf-8")
            manifest = {"schema_version": "3.2", "status": "completed", "run_id": "synthetic",
                        "output_dir": str(output),
                        "artifact_hashes": {"readable_turns.v1.json": file_hash(run / "readable_turns.v1.json")},
                        "output_hashes": {"meeting_readable_transcript.md":
                                          file_hash(output / "meeting_readable_transcript.md")}}
            (run / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            self.assertEqual(load_source(run).rows[0]["text"], rows[0]["text"])
            (output / "meeting_readable_transcript.md").write_text("tampered", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "source hash mismatch"):
                load_source(run)


if __name__ == "__main__":
    unittest.main()
