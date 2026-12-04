"""Synthetic L43 checks for exact anchors, context evidence, and protected facts."""

import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_readable_polish_l43 import accept_compiled, compile_phase, context_word_evidence
from live_readable_polish_l43_candidates import context_word_options, punctuation_options
from live_readable_polish_l43_replay import revalidate_selected
from live_readable_polish_l43_model import select_options
from live_readable_polish_shadow import apply_edits


def row(number: int, text: str, start: int = 0, speaker: str = "speaker_1") -> dict:
    return {"turn_id": f"turn_{number:04d}", "capture_index": 1,
            "start_ms": start, "end_ms": start + 1000,
            "speaker_id": speaker, "text": text,
            "parts": [{"text": text, "review_state": "verified_source",
                       "protected_reply": False}]}


def proposal(turn: str, before: str, after: str) -> dict:
    return {"turn_id": turn, "before": before, "after": after}


class TestL43Safety(unittest.TestCase):
    def test_punctuation_changes_only_punctuation(self):
        rows = [row(1, "我们讨论。然后决定")]
        compiled, rejected = compile_phase({"edits": [
            proposal("turn_0001", "讨论。然后", "讨论，然后"),
            proposal("turn_0001", "然后决定", "然后就决定")]}, rows, 0, 1, "punct")
        self.assertEqual(len(compiled), 1)
        self.assertEqual(rejected[0]["reason"], "not_punctuation_only")
        accepted, rejected = accept_compiled(compiled, rows, 0, 1)
        self.assertEqual(rejected, [])
        self.assertEqual(apply_edits(rows, accepted)[0]["text"], "我们讨论，然后决定")

    def test_contextual_nonphonetic_replacement_requires_original_evidence(self):
        rows = [row(1, "项目资料已经齐备"), row(2, "项目资科随后归档", start=1000)]
        compiled, rejected = compile_phase({"edits": [
            proposal("turn_0002", "项目资科", "项目资料")]}, rows, 1, 2, "context_word")
        self.assertEqual(rejected, [])
        self.assertEqual(len(compiled), 1)
        self.assertEqual(compiled[0]["before"], "科")
        self.assertEqual(compiled[0]["after"], "料")
        self.assertEqual(compiled[0]["evidence"]["phrase"], "项目资料")
        self.assertEqual(compiled[0]["review_state"], "requires_audio_or_human_reference")
        accepted, rejected = accept_compiled(compiled, rows, 1, 2)
        self.assertEqual(rejected, [])
        self.assertEqual(apply_edits(rows, accepted)[1]["text"], "项目资料随后归档")

    def test_context_without_evidence_is_rejected(self):
        rows = [row(1, "项目资科随后归档")]
        compiled, rejected = compile_phase({"edits": [
            proposal("turn_0001", "项目资科", "项目资料")]}, rows, 0, 1, "context_word")
        self.assertEqual(compiled, [])
        self.assertEqual(rejected[0]["reason"], "no_matching_source_phrase")

    def test_context_evidence_cannot_change_referent_or_quantity(self):
        rows = [row(1, "你负责设计，两个人负责复核"),
                row(2, "他负责设计，三个人负责复核", start=1000)]
        compiled, rejected = compile_phase({"edits": [
            proposal("turn_0002", "他负责", "你负责"),
            proposal("turn_0002", "三个人", "两个人")]}, rows, 1, 2, "context_word")
        self.assertEqual(compiled, [])
        self.assertEqual([item["reason"] for item in rejected],
                         ["pronoun_quantity_or_modality_change"] * 2)

    def test_repeated_text_cannot_break_because_or_change_intensity(self):
        rows = [row(1, "二期工程已经交付，很正常"),
                row(2, "二期工因为延期，太正常", start=1000)]
        compiled, rejected = compile_phase({"edits": [
            proposal("turn_0002", "二期工因", "二期工程"),
            proposal("turn_0002", "太正常", "很正常")]}, rows, 1, 2, "context_word")
        self.assertEqual(compiled, [])
        self.assertEqual([item["reason"] for item in rejected],
                         ["discourse_or_temporal_phrase_change",
                          "pronoun_quantity_or_modality_change"])

    def test_negation_name_and_short_reply_are_protected(self):
        rows = [row(1, "不是这个安排，张总已回答"), row(2, "是的", 1000, "speaker_2")]
        rows[1]["parts"][0]["protected_reply"] = True
        a, b = compile_phase({"edits": [proposal("turn_0001", "不是", "是的")]}, rows, 0, 1, "context_word")
        self.assertEqual(a, [])
        self.assertEqual(b[0]["reason"], "protected_word")
        a, b = compile_phase({"edits": [proposal("turn_0001", "张总", "王总")]}, rows, 0, 1, "context_word")
        self.assertEqual(a, [])
        self.assertEqual(b[0]["reason"], "possible_person_or_organization_name")
        a, _ = compile_phase({"edits": [proposal("turn_0002", "是的", "好的")]}, rows, 1, 2, "context_word")
        self.assertEqual(a, [])

    def test_ambiguous_anchor_and_word_insertion_fail(self):
        rows = [row(1, "计划。计划。稍后再谈")]
        _, rejected = compile_phase({"edits": [proposal("turn_0001", "计划。", "计划，")]},
                                     rows, 0, 1, "punct")
        self.assertEqual(rejected[0]["reason"], "ambiguous_or_missing_anchor")
        _, rejected = compile_phase({"edits": [proposal("turn_0001", "稍后", "稍后再")]},
                                     rows, 0, 1, "context_word")
        self.assertEqual(rejected[0]["reason"], "not_equal_length_han_substitution")

    def test_generic_source_candidates_find_punctuation_and_repeated_term(self):
        rows = [row(1, "项目资料已经讨论。然后决定"),
                row(2, "项目资料已经归档", 1000),
                row(3, "项目资科也要归档", 2000)]
        punct = punctuation_options(rows, 0, 3)
        words = context_word_options(rows, 0, 3)
        self.assertTrue(any(o["turn_id"] == "turn_0001" and o["after"].count("，") == 1
                            for o in punct))
        self.assertTrue(any(o["turn_id"] == "turn_0003" and o["before"] == "项目资科"
                            and o["after"] == "项目资料" for o in words))

    def test_replay_rechecks_old_model_selection_under_new_guard(self):
        rows = [row(1, "你负责项目资料"),
                row(2, "他负责项目资科", start=1000)]
        options = [proposal("turn_0002", "他负责", "你负责"),
                   proposal("turn_0002", "项目资科", "项目资料")]
        windows = [{"index": 0, "start": 1, "end": 2,
                    "phases": [{"phase": "context_word", "selected_ids": ["w000", "w001"],
                                "options": [{"id": f"w{i:03d}", **item, "proposal": item}
                                            for i, item in enumerate(options)]}]}]
        accepted, rejected, guarded = revalidate_selected(rows, windows)
        self.assertEqual([(e["before"], e["after"]) for e in accepted], [("科", "料")])
        self.assertEqual(rejected[0]["reason"], "pronoun_quantity_or_modality_change")
        self.assertEqual(guarded[0]["accepted"], 1)

    def test_choice_prompt_example_uses_offered_phase_id(self):
        rows = [row(1, "我们讨论。然后决定")]
        class Server:
            url = "http://example.invalid"
        prompts = []
        def fake_post(url, payload, timeout):
            prompts.append(payload["content"] if url.endswith("/tokenize") else payload["prompt"])
            return {"tokens": [1]} if url.endswith("/tokenize") else {"content": '{"accept_ids":[]}'}
        with patch("live_readable_polish_l43_model._post", side_effect=fake_post):
            selected, _ = select_options(Server(), rows, rows, 0, 1, [], [], "punct",
                                         [{"id": "p000", "turn_id": "turn_0001",
                                           "before": "讨论。然后", "after": "讨论，然后"}])
        self.assertEqual(selected, {"accept_ids": []})
        self.assertIn('"accept_ids":["p000"]', prompts[0])
        self.assertNotIn('"accept_ids":["w000"]', prompts[0])


if __name__ == "__main__":
    unittest.main()
