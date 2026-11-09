import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from timely_record import filter_fragment_abstracts, summary_stage  # noqa: E402


class SummaryFallbackTests(unittest.TestCase):
    def test_long_meeting_drops_isolated_short_fragment(self):
        transcript = {"segments": [{"id": f"seg_{i:04d}",
                                     "text": "太简单" if i == 1 else "有关工程范围的完整说明和背景信息。"}
                                    for i in range(1, 12)]}
        minutes = {"abstract": [
            {"claim_id": "short", "segment_ids": ["seg_0001"]},
            {"claim_id": "supported", "segment_ids": ["seg_0002", "seg_0003"]}]}
        warnings = filter_fragment_abstracts(minutes, transcript)
        self.assertEqual([x["claim_id"] for x in minutes["abstract"]], ["supported"])
        self.assertEqual(len(warnings), 1)

    def test_truncated_global_merge_keeps_valid_window_claims(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            transcript = {"schema_version": "1.0", "duration_ms": 8000,
                          "segments": [
                              {"id": "seg_0001", "start_ms": 0, "end_ms": 3000,
                               "speaker_ids": [], "text": "第一段讨论设计范围。"},
                              {"id": "seg_0002", "start_ms": 4000, "end_ms": 7000,
                               "speaker_ids": [], "text": "第二段讨论工程范围。"}]}
            (run / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False))

            def candidate(segment_id, text):
                return json.dumps({"abstract": [{"texts": {"zh": text},
                                                   "segment_ids": [segment_id]}],
                                   "topics": [], "decisions": [], "action_items": [],
                                   "risks": [], "open_questions": []}, ensure_ascii=False)

            def fake_command(args, log, timeout):
                label = Path(log).stem
                if label == "summary_001":
                    value = candidate("seg_0001", "讨论设计范围")
                elif label == "summary_002":
                    value = candidate("seg_0002", "讨论工程范围")
                else:
                    value = '{"abstract":['
                return SimpleNamespace(stdout=value)

            config = {"summary": "llama_cpp_mobile", "summary_window_chars": 20,
                      "summary_max_tokens": 100, "summary_global_max_tokens": 100}
            paths = {"summary_runtime": {"path": "fake-runtime"},
                     "summary": {"path": "fake-model"}}
            with patch("timely_record.command", side_effect=fake_command):
                summary_stage(run, config, paths, "zh", None, None)
            result = json.loads((run / "minutes.json").read_text())
            self.assertEqual(len(result["abstract"]), 2)
            self.assertIn("Global merge failed", result["merge_warnings"][0])


if __name__ == "__main__":
    unittest.main()
