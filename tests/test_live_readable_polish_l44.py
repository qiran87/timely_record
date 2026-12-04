"""Synthetic L44 checks for clause commas, literal stutters and source safety."""

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_readable_polish_l44 import _anchor, accept_surface, literal_rule_ids, surface_options
from live_readable_polish_l44_replay import revalidate_choices
from live_readable_polish_shadow import apply_edits


def row(number: int, text: str, *, speaker: str = "speaker_1", protected=False) -> dict:
    return {"turn_id": f"turn_{number:04d}", "capture_index": 1,
            "start_ms": number * 1000, "end_ms": number * 1000 + 1000,
            "speaker_id": speaker, "text": text,
            "parts": [{"text": text, "protected_reply": protected,
                       "review_state": "verified_source"}]}


class SurfaceTests(unittest.TestCase):
    def test_clause_comma_and_stutters_are_separate_choices(self):
        rows = [row(1, "第二呢计划计划继续，没没做，或者或者再安排")]
        options = surface_options(rows, 0, 1)
        self.assertEqual({o["deleted_unit"] for o in options if o["kind"] == "DISFLUENCY"},
                         {"计划", "没", "或者"})
        self.assertEqual(sum(o["kind"] == "PUNCT_INSERT" for o in options), 1)
        self.assertEqual({o["deleted_unit"] if o["kind"] == "DISFLUENCY" else o["lead_in"]
                          for o in options if o["id"] in literal_rule_ids(options)},
                         {"没", "第二呢"})
        accepted, rejected = accept_surface(rows, 0, 1, options, [o["id"] for o in options])
        self.assertEqual(rejected, [])
        self.assertEqual(apply_edits(rows, accepted)[0]["text"],
                         "第二呢，计划继续，没做，或者再安排")

    def test_acknowledgement_and_existing_comma_are_preserved(self):
        rows = [row(1, "第二呢，计划继续。对对对，天天讨论"),
                row(2, "是的", speaker="speaker_2", protected=True),
                row(3, "对对对对对", speaker="speaker_2"),
                row(4, "弄的好弄的好，可能是强调")]
        self.assertEqual(surface_options(rows, 0, 2), [])
        self.assertEqual(surface_options(rows, 2, 3), [])
        self.assertFalse(any(o.get("deleted_unit") == "弄的好"
                             for o in surface_options(rows, 3, 4)))

    def test_tampered_anchor_and_seed_overlap_are_rejected(self):
        rows = [row(1, "第二呢计划计划继续")]
        options = surface_options(rows, 0, 1)
        repeat = next(o for o in options if o["kind"] == "DISFLUENCY")
        tampered = {**repeat, "after": "任意改写"}
        accepted, rejected = accept_surface(rows, 0, 1, [tampered], [tampered["id"]])
        self.assertEqual(accepted, [])
        self.assertEqual(rejected[0]["reason"], "source_anchor_mismatch")
        accepted, rejected = accept_surface(
            rows, 0, 1, [repeat], [repeat["id"]],
            [{"turn_id": "turn_0001", "start": repeat["start"], "end": repeat["end"]}])
        self.assertEqual(accepted, [])
        self.assertEqual(rejected[0]["reason"], "overlap")

    def test_replay_drops_old_affirmation_choice(self):
        rows = [row(1, "对对对对对，计划计划继续")]
        valid = next(o for o in surface_options(rows, 0, 1)
                     if o.get("deleted_unit") == "计划")
        before, after = _anchor(rows[0]["text"], 2, 4, "")
        old_reply = {"id": "old_reply", "kind": "DISFLUENCY", "turn_id": "turn_0001",
                     "start": 2, "end": 4, "before": before, "after": after,
                     "deleted_unit": "对对"}
        old = {"seed_edits": [], "windows": [{"index": 0, "start": 0, "end": 1,
               "status": "completed", "options": [old_reply, valid],
               "selected_ids": ["old_reply", valid["id"]], "literal_rule_ids": []}]}
        accepted, dropped, _ = revalidate_choices(rows, old)
        self.assertEqual([e["before"] for e in accepted], ["计划"])
        self.assertEqual(dropped[0]["reason"], "no_longer_allowed_by_guard")


if __name__ == "__main__":
    unittest.main()
