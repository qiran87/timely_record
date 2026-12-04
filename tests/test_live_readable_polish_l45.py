"""Synthetic L45 checks for unified rewrite identity and meaning guards."""

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_readable_polish_l45 import accept_revisions, _candidate_rows, validate_revision
from live_readable_polish_l45_model import build_prompt
from live_readable_polish_l45_units import assemble_rows, split_rows


def row(number: int, text: str, *, speaker="speaker_1", protected=False) -> dict:
    return {"turn_id": f"turn_{number:04d}", "capture_index": 1,
            "start_ms": number * 1000, "end_ms": number * 1000 + 1000,
            "speaker_id": speaker, "text": text,
            "parts": [{"text": text, "protected_reply": protected,
                       "review_state": "verified_source",
                       "source_ref": {"source_unit_id": f"unit_{number:04d}"}}]}


class UnifiedRewriteTests(unittest.TestCase):
    def test_clear_row_is_kept_and_only_changed_row_returned(self):
        rows = [row(1, "我们明天讨论方案。"),
                row(2, "然后然后看项目资料，之后归档。", speaker="speaker_2")]
        revisions, rejected = accept_revisions({"revisions": [{
            "turn_id": "turn_0002", "rewritten_text": "然后看项目资料，之后归档。"}]},
            rows, 0, 2)
        self.assertEqual(rejected, [])
        self.assertEqual(len(revisions), 1)
        candidate = _candidate_rows(rows, revisions)
        self.assertEqual(candidate[0]["text"], rows[0]["text"])
        self.assertEqual(candidate[1]["text"], "然后看项目资料，之后归档。")
        self.assertEqual(candidate[1]["speaker_id"], "speaker_2")

    def test_punctuation_and_short_context_completion_allowed_in_shadow(self):
        rows = [row(1, "项目资料已经齐备。然后归档。"),
                row(2, "项目资科齐备。随后归档。")]
        result, reason = validate_revision(rows[1], "项目资料齐备，随后归档。", rows, 1)
        self.assertIsNone(reason)
        self.assertEqual(result["review_state"], "unverified_context_rewrite")
        self.assertTrue(result["changes"])
        self.assertTrue(all(change["source_refs"] for change in result["changes"]))
        self.assertEqual(result["lexical_addition_review_state"], "unverified_text_inference")

    def test_number_negation_temporal_name_and_pronoun_change_rejected(self):
        cases = [("三期工程已经完成。", "二期工程已经完成。"),
                 ("这个方案不能提交。", "这个方案可以提交。"),
                 ("我们明天再讨论。", "我们今天再讨论。"),
                 ("张总负责项目资料。", "王总负责项目资料。"),
                 ("他负责项目资料。", "你负责项目资料。")]
        for before, after in cases:
            with self.subTest(before=before):
                rows = [row(1, before)]
                result, reason = validate_revision(rows[0], after, rows, 0)
                self.assertIsNone(result)
                self.assertIsNotNone(reason)

    def test_short_reply_outside_target_duplicate_and_overrewrite_fail(self):
        rows = [row(1, "是的", protected=True), row(2, "我们讨论项目资料归档。")]
        proposals = {"revisions": [
            {"turn_id": "turn_0001", "rewritten_text": "好"},
            {"turn_id": "turn_9999", "rewritten_text": "别人说的话"},
            {"turn_id": "turn_0002", "rewritten_text": "我们讨论项目资料，再归档。"},
            {"turn_id": "turn_0002", "rewritten_text": "重复提交"}]}
        accepted, rejected = accept_revisions(proposals, rows, 0, 2)
        self.assertEqual(len(accepted), 1)
        self.assertEqual([r["reason"] for r in rejected],
                         ["short_or_protected_reply", "outside_target", "duplicate_turn_id"])
        result, reason = validate_revision(rows[1], "无关内容和新观点完全替代", rows, 1)
        self.assertIsNone(result)
        self.assertIsNotNone(reason)

    def test_prompt_uses_one_unified_target_and_read_only_context(self):
        rows = [row(1, "我们明天讨论方案。"), row(2, "然后然后看资料。")]
        prompt = build_prompt(rows, rows, 1, 2, rows[:1], [])
        self.assertIn("同一次改写中综合处理标点和文字", prompt)
        self.assertIn('"turn_id":"turn_0002"', prompt)
        self.assertIn('"reader_text":"我们明天讨论方案。"', prompt)
        self.assertIn("没有需要改的句段时输出空数组", prompt)

    def test_sentence_units_are_lossless_and_reject_only_bad_clause(self):
        rows = [row(1, "前一项已经完成。第二呢计划计划继续。最后保留原意见。")]
        units = split_rows(rows)
        self.assertEqual("".join(unit["text"] for unit in units), rows[0]["text"])
        self.assertTrue(all("".join(p["text"] for p in unit["parts"]) == unit["text"]
                            for unit in units))
        good = next(unit for unit in units if "计划计划" in unit["text"])
        bad = next(unit for unit in units if "最后" in unit["text"])
        proposal = {"revisions": [
            {"turn_id": good["turn_id"], "rewritten_text": "第二呢，计划继续。"},
            {"turn_id": bad["turn_id"], "rewritten_text": "最后不保留原意见。"}]}
        accepted, rejected = accept_revisions(proposal, units, 0, len(units))
        self.assertEqual(len(accepted), 1)
        self.assertEqual(len(rejected), 1)
        result = assemble_rows(rows, units, accepted)
        self.assertEqual(result[0]["text"],
                         "前一项已经完成。第二呢，计划继续。最后保留原意见。")

    def test_short_broken_period_stays_with_following_clause(self):
        rows = [row(1, "还差一。很多材料需要整理。")]
        units = split_rows(rows)
        self.assertEqual(len(units), 1)

    def test_ambiguous_negation_and_deleted_terminal_boundary_fail(self):
        cases = [
            ("甲方也不会也会想。", "甲方也不会想。", "ambiguous_negation"),
            ("按照培训中那个这个。", "按照培训中那个这个", "terminal_boundary_removed"),
        ]
        for before, after, expected in cases:
            with self.subTest(before=before):
                rows = [row(1, before)]
                revision, reason = validate_revision(rows[0], after, rows, 0)
                self.assertIsNone(revision)
                self.assertEqual(reason, expected)

    def test_other_is_not_a_pronoun_and_number_stutter_is_not_a_fact_change(self):
        rows = [row(1, "两两个个企业还要做什么事情。")]
        revision, reason = validate_revision(
            rows[0], "两个企业还要做其他事情。", rows, 0)
        self.assertIsNone(reason)
        self.assertIsNotNone(revision)
        rows = [row(1, "他负责跟其他企业沟通。")]
        revision, reason = validate_revision(
            rows[0], "其他企业负责沟通。", rows, 0)
        self.assertIsNone(revision)
        self.assertEqual(reason, "protected_word_change")

    def test_long_spoken_clause_can_have_many_small_edits(self):
        before = ("如果说是。项目组组正在讨论在合同变更这件事情其实很挺难的，"
                  "要走各种各样的途径双方都得同意，还有做出补偿或者做什么。")
        after = ("如果项目组正在讨论合同变更这件事，其实很困难，"
                 "需要走各种途径，双方都得同意，并且要做出补偿或者做其他事情。")
        rows = [row(1, before)]
        revision, reason = validate_revision(rows[0], after, rows, 0)
        self.assertIsNone(reason)
        self.assertEqual(revision["candidate_text"], after)

    def test_rejected_rewrite_salvages_only_the_proposed_lead_in_comma(self):
        before = "第二呢就工程工程它一二期招标的工程范围它都哪些？"
        rows = [row(1, before)]
        proposal = {"revisions": [{"turn_id": "turn_0001",
                                   "rewritten_text": "第二呢，就是工程一二期招标的工程范围都包括哪些？"}]}
        accepted, rejected = accept_revisions(proposal, rows, 0, 1)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["candidate_text"],
                         "第二呢，就工程工程它一二期招标的工程范围它都哪些？")
        self.assertEqual(accepted[0]["review_state"], "punctuation_only")
        self.assertEqual(rejected[0]["reason"], "protected_word_change")
        self.assertTrue(rejected[0]["partial_salvage"])
        no_comma = {"revisions": [{"turn_id": "turn_0001",
                                  "rewritten_text": "第二呢就是工程一二期招标的工程范围都包括哪些？"}]}
        accepted, rejected = accept_revisions(no_comma, rows, 0, 1)
        self.assertEqual(accepted, [])
        self.assertFalse(rejected[0]["partial_salvage"])


if __name__ == "__main__":
    unittest.main()
