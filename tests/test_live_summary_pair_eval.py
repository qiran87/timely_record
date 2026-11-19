import tempfile
import unittest
from pathlib import Path

from src import live_summary_pair_eval as pair


class LiveSummaryPairEvalTest(unittest.TestCase):
    def test_structural_score_does_not_claim_semantic_accuracy(self):
        source = {"schema_version": "1.0", "input_sha256": "a" * 64,
                  "duration_ms": 1000, "segments": [{"id": "seg_0001", "start_ms": 0,
                  "end_ms": 1000, "speaker_ids": [], "speaker_status": "unknown",
                  "text": "还需要核对", "language": "mixed", "flags": []}]}
        minutes = pair.core.empty_minutes("zh")
        minutes["status"] = "draft"
        minutes["review_required"] = True
        minutes["topics"] = [{"claim_id": "claim_0001", "texts": {"zh": "需要核对"},
                             "segment_ids": ["seg_0001"]}]
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            pair.core.dump(work / "transcript.json", source)
            pair.core.dump(work / "minutes.json", minutes)
            (work / "meeting_minutes.md").write_text("# 会议纪要\n", encoding="utf-8")
            (work / "logs").mkdir()
            (work / "logs/summary_001.log").write_text(
                "tool=llama-completion status=completed exit_code=0 elapsed_seconds=12.5\n",
                encoding="utf-8")
            result = pair.inspect_work(work, source, "zh")
            self.assertEqual(result["claim_count"], 1)
            self.assertEqual(result["valid_citation_count"], 1)
            self.assertEqual(result["model_elapsed_seconds"], 12.5)
            self.assertEqual(result["semantic_fact_precision"]["status"], "not_evaluable")
            with self.assertRaisesRegex(ValueError, "Markdown"):
                pair.inspect_work(work, source, "zh", {"seg_0001": {
                    "session_id": "session_1", "segment_id": "event_1:1"}})
            source["segments"][0]["text"] = "不同的源文字"
            with self.assertRaisesRegex(ValueError, "frozen source"):
                pair.inspect_work(work, source, "zh")


if __name__ == "__main__":
    unittest.main()
