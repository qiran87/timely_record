import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from timely_record import (DemoError, command, filter_fragment_abstracts,
                           filter_unconfirmed_claims,
                           filter_unconfirmed_claims_a1b, summary_stage)  # noqa: E402
from summary_grammar import grammar  # noqa: E402


class SummaryFallbackTests(unittest.TestCase):
    def test_bounded_summary_grammar_keeps_citation_ids_and_closes_each_array(self):
        value = grammar(["zh"], ["seg_0001", "seg_0002"], max_items=4, text_chars=100)
        self.assertIn('claim-array ::= "[" ws (claim ("," ws claim){0,3})? "]"', value)
        self.assertIn('action-array ::= "[" ws (action ("," ws action){0,3})? "]"', value)
        self.assertIn('{0,100} "\\\"" ws', value)
        self.assertIn('"\\\"seg_0001\\\""', value)
        self.assertIn('"\\\"seg_0002\\\""', value)

    def test_descriptive_mainly_provides_is_not_an_assigned_action(self):
        transcript = {"segments": [{"id": "seg_0001",
            "text": "第三类为豆制品，主要是提供蛋白质。"},
            {"id": "seg_0002", "text": "请你确认膳食数据。"}]}
        minutes = {"decisions": [], "action_items": [
            {"claim_id": "c1", "segment_ids": ["seg_0001"]},
            {"claim_id": "c2", "segment_ids": ["seg_0002"]}]}
        filter_unconfirmed_claims(minutes, transcript)
        self.assertEqual([item["claim_id"] for item in minutes["action_items"]], ["c2"])

    def test_a1b_does_not_turn_conflicting_cues_into_a_decision(self):
        transcript = {"segments": [{"id": "seg_0001",
                                     "text": "有人同意该提案，另有人不同意，仍需讨论。"}]}
        minutes = {"decisions": [{"claim_id": "c1", "segment_ids": ["seg_0001"]}],
                   "action_items": []}
        warnings = filter_unconfirmed_claims_a1b(minutes, transcript)
        self.assertEqual(minutes["decisions"], [])
        self.assertIn("ambiguous", warnings[0])

    def test_a1_changes_only_window_prompt_and_keeps_existing_grammar_and_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            transcript = {"schema_version": "1.0", "duration_ms": 3000,
                          "segments": [{"id": "seg_0001", "start_ms": 0, "end_ms": 3000,
                                        "speaker_ids": [], "text": "如果条件满足，再安排复核。"}]}
            paths = {"summary_runtime": {"path": "fake-runtime"},
                     "summary": {"path": "fake-model"}}
            prompts, grammars = [], []

            def fake_command(args, log, timeout):
                prompts.append(args[args.index("-p") + 1])
                grammars.append(Path(args[args.index("--grammar-file") + 1]).read_text())
                return SimpleNamespace(stdout=json.dumps({
                    "abstract": [], "topics": [], "decisions": [], "action_items": [],
                    "risks": [], "open_questions": []}))

            with patch("timely_record.command", side_effect=fake_command):
                for profile in ("baseline", "a1"):
                    run = root / profile
                    run.mkdir()
                    (run / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False))
                    summary_stage(run, {"summary": "llama_cpp_desktop"}, paths,
                                  "zh", None, None, profile)
            self.assertEqual(grammars[0], grammars[1])
            self.assertIn("如果条件满足，再安排复核。", prompts[0])
            self.assertIn("如果条件满足，再安排复核。", prompts[1])
            self.assertNotEqual(prompts[0], prompts[1])
            self.assertIn("总条目不超过 6 条", prompts[1])
            self.assertNotIn("总条目不超过 6 条", prompts[0])

    def test_short_summary_preserves_output_budget_and_limits_threads(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            transcript = {"schema_version": "1.0", "duration_ms": 12000,
                          "segments": [{"id": "seg_0001", "start_ms": 0, "end_ms": 5000,
                                        "speaker_ids": [], "text": "讨论设计范围。"}]}
            (run / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False))
            seen = []
            def fake_command(args, log, timeout):
                seen.append(args)
                return SimpleNamespace(stdout=json.dumps({
                    "abstract": [], "topics": [], "decisions": [], "action_items": [],
                    "risks": [], "open_questions": []}))
            paths = {"summary_runtime": {"path": "fake-runtime"},
                     "summary": {"path": "fake-model"}}
            with patch("timely_record.command", side_effect=fake_command), \
                 patch("timely_record.os.cpu_count", return_value=2):
                summary_stage(run, {"summary": "llama_cpp_desktop"}, paths, "zh", None, None)
            self.assertEqual(len(seen), 1)
            args = seen[0]
            self.assertEqual(args[args.index("-t") + 1], "2")
            self.assertEqual(args[args.index("-c") + 1], "8192")
            self.assertEqual(args[args.index("-n") + 1], "1200")

    def test_multibyte_prompt_preserves_configured_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            transcript = {"schema_version": "1.0", "duration_ms": 12000,
                          "segments": [{"id": "seg_0001", "start_ms": 0, "end_ms": 5000,
                                        "speaker_ids": [], "text": "中" * 900}]}
            (run / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False))
            seen = []
            def fake_command(args, log, timeout):
                seen.append(args)
                return SimpleNamespace(stdout=json.dumps({
                    "abstract": [], "topics": [], "decisions": [], "action_items": [],
                    "risks": [], "open_questions": []}))
            paths = {"summary_runtime": {"path": "fake-runtime"},
                     "summary": {"path": "fake-model"}}
            config_path = Path(__file__).resolve().parents[1] / "config/models.lock.json"
            config = json.loads(config_path.read_text())["configs"]["desktop-sensevoice-aligned-nemotron3-qwen4-v1"]
            self.assertEqual(config["summary_window_chars"], 4000)
            with patch("timely_record.command", side_effect=fake_command):
                summary_stage(run, config, paths, "zh", None, None)
            self.assertEqual(seen[0][seen[0].index("-c") + 1], "8192")
            self.assertEqual(seen[0][seen[0].index("-n") + 1], "1200")

    def test_long_meeting_preserves_quality_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            transcript = {"schema_version": "1.0", "duration_ms": 225000,
                          "segments": [{"id": f"seg_{index:04d}", "start_ms": index * 2500,
                                        "end_ms": index * 2500 + 2000, "speaker_ids": ["speaker_1"],
                                        "text": "讨论待办事项、期限和依赖条件。" * 2}
                                       for index in range(1, 82)]}
            (run / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False))
            seen = []
            def fake_command(args, log, timeout):
                seen.append(args)
                return SimpleNamespace(stdout=json.dumps({
                    "abstract": [], "topics": [], "decisions": [], "action_items": [],
                    "risks": [], "open_questions": []}))
            paths = {"summary_runtime": {"path": "fake-runtime"},
                     "summary": {"path": "fake-model"}}
            config_path = Path(__file__).resolve().parents[1] / "config/models.lock.json"
            config = json.loads(config_path.read_text())["configs"]["desktop-sensevoice-aligned-nemotron3-qwen4-v1"]
            with patch("timely_record.command", side_effect=fake_command):
                summary_stage(run, config, paths, "zh", None, None)
            self.assertGreater(len(seen), 1)
            self.assertTrue(all(args[args.index("-c") + 1] == "8192" for args in seen))
            self.assertTrue(all(args[args.index("-n") + 1] == "1200" for args in seen))

    def test_live_summary_can_skip_a_merge_that_would_not_be_published(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            transcript = {"schema_version": "1.0", "duration_ms": 20000,
                "segments": [{"id": f"seg_{index:04d}", "start_ms": index * 1000,
                    "end_ms": index * 1000 + 900, "speaker_ids": [],
                    "text": "讨论当前计划与实际进展。"}
                    for index in range(1, 21)]}
            (run / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False))
            calls = []
            def fake_command(args, log, timeout):
                calls.append(log.name)
                return SimpleNamespace(stdout=json.dumps({"abstract": [], "topics": [],
                    "decisions": [], "action_items": [], "risks": [], "open_questions": []}))
            with patch("timely_record.command", side_effect=fake_command):
                summary_stage(run, {"summary": "llama_cpp_desktop", "summary_window_chars": 120,
                    "summary_skip_global_merge": True},
                    {"summary_runtime": {"path": "fake-runtime"},
                     "summary": {"path": "fake-model"}}, "zh", None, None)
            self.assertGreater(len(calls), 1)
            self.assertFalse(any("global" in name for name in calls))

    def test_summary_native_timeout_is_not_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            transcript = {"schema_version": "1.0", "duration_ms": 12000,
                          "segments": [{"id": "seg_0001", "start_ms": 0, "end_ms": 5000,
                                        "speaker_ids": [], "text": "讨论设计范围。"}]}
            (run / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False))
            paths = {"summary_runtime": {"path": "fake-runtime"},
                     "summary": {"path": "fake-model"}}
            with patch("timely_record.command", side_effect=DemoError("TIMEOUT", "slow")) as invoked:
                with self.assertRaisesRegex(DemoError, "slow"):
                    summary_stage(run, {"summary": "llama_cpp_desktop"}, paths, "zh", None, None)
            self.assertEqual(invoked.call_count, 1)
            self.assertFalse((run / "raw/summary_001_retry1.gbnf").exists())

    def test_truncated_json_retry_gets_more_output_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            transcript = {"schema_version": "1.0", "duration_ms": 5000,
                          "segments": [{"id": "seg_0001", "start_ms": 0, "end_ms": 5000,
                                        "speaker_ids": ["speaker_1"], "text": "讨论设计范围。"}]}
            (run / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False))
            seen = []
            def fake_command(args, log, timeout):
                seen.append(args)
                if len(seen) == 1:
                    return SimpleNamespace(stdout='{"abstract":[{"texts":{"zh":"讨论')
                return SimpleNamespace(stdout=json.dumps({"abstract": [], "topics": [],
                    "decisions": [], "action_items": [], "risks": [], "open_questions": []}))
            paths = {"summary_runtime": {"path": "fake-runtime"},
                     "summary": {"path": "fake-model"}}
            with patch("timely_record.command", side_effect=fake_command):
                summary_stage(run, {"summary": "llama_cpp_desktop"}, paths, "zh", None, None)
            self.assertEqual([args[args.index("-n") + 1] for args in seen], ["1200", "2400"])
            self.assertIn("close the JSON object", seen[1][seen[1].index("-p") + 1])

    def test_native_timeout_records_duration_without_private_argv(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "tool.log"
            with self.assertRaises(DemoError) as raised:
                command([sys.executable, "-c", "import time; time.sleep(2)"], log, timeout=0.1)
            self.assertEqual(raised.exception.code, "TIMEOUT")
            record = log.read_text()
            self.assertIn("status=timeout", record)
            self.assertIn("elapsed_seconds=", record)
            self.assertNotIn("time.sleep", record)

    def test_long_meeting_drops_isolated_short_fragment(self):
        transcript = {"segments": [{"id": f"seg_{i:04d}",
                                     "text": "太简单" if i == 1 else "有关待办事项的完整说明和背景信息。"}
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
                               "speaker_ids": [], "text": "第二段讨论完成条件。"}]}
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
                    value = candidate("seg_0002", "讨论完成条件")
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
