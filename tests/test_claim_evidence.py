import copy
import unittest

from src.claim_evidence import build_source_index, project_verified_items, validate_candidate


class ClaimEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.source = {"schema_version": "1.0", "input_sha256": "a" * 64,
                       "segments": [{"id": "seg_0001", "text": "如果核对完成，再决定是否提交。",
                                     "start_ms": 0, "end_ms": 1500, "speaker_ids": [],
                                     "speaker_status": "unknown"}]}
        self.index = build_source_index(self.source, {"seg_0001": {
            "session_id": "session_1", "segment_id": "event_1:1"}})
        self.unit = next(iter(self.index.values()))
        self.ref = {"unit_id": self.unit["unit_id"], "char_start": 0,
                    "char_end": len(self.unit["text"]), "quote": self.unit["text"],
                    "source_hash": self.unit["source_hash"]}

    def candidate(self, kind="decision"):
        return {"items": [{"id": "item_1", "kind": kind, "text": "核对后再决定是否提交",
                            "refs": [self.ref], "polarity": "unknown", "modality": "conditional",
                            "condition": "核对完成", "owner": None, "due": None,
                            "uncertain_slots": []}], "lexical_choices": []}

    def test_exact_codepoint_and_hash_and_target_checks(self):
        candidate = self.candidate()
        checked = validate_candidate(candidate, self.index, {self.unit["unit_id"]})
        self.assertEqual(len(checked), 1)
        for field, value in (("quote", "伪造引文"), ("char_start", 1),
                             ("source_hash", "0" * 64)):
            bad = copy.deepcopy(candidate)
            bad["items"][0]["refs"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_candidate(bad, self.index, {self.unit["unit_id"]})
        with self.assertRaisesRegex(ValueError, "no target"):
            validate_candidate(candidate, self.index, set())

    def test_conditional_decision_is_unresolved_in_shadow_projection(self):
        items = validate_candidate(self.candidate(), self.index, {self.unit["unit_id"]})
        minutes, ledger = project_verified_items(items, self.index, "zh")
        self.assertEqual(minutes["decisions"], [])
        self.assertEqual(ledger[0]["projection"], "unresolved")
        self.assertEqual(ledger[0]["semantic_support"], "not_evaluated")


if __name__ == "__main__":
    unittest.main()
