import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from summary_recall import append_list_details, checked_items, choose_numbered_list
from timely_record import DemoError, empty_minutes, read, summary_stage


def segment(number, text):
    return {"id": f"seg_{number:04d}", "start_ms": number * 1000,
            "end_ms": number * 1000 + 900, "speaker_ids": ["speaker_1"], "text": text}


class SummaryRecallTests(unittest.TestCase):
    def test_list_detector_and_evidence_rules(self):
        source = [segment(1, "第一阶段是设计，明确范围。"),
                  segment(2, "第二阶段是开发，交付代码。"),
                  segment(3, "第三阶段是验收，确认结果。")]
        chosen = choose_numbered_list(source)
        self.assertEqual(chosen.markers, ("第一阶段", "第二阶段", "第三阶段"))
        good = {"items": [[f"{marker}完成相应工作。", [f"seg_{i:04d}"]]
                          for i, marker in enumerate(chosen.markers, 1)]}
        self.assertEqual(len(checked_items(good, chosen)), 3)
        good["items"][1][1] = ["seg_0001"]
        with self.assertRaises(ValueError):
            checked_items(good, chosen)
        self.assertIsNone(choose_numbered_list([segment(1, "请讨论这个问题。")]))

    def test_list_postprocess_preserves_ambiguous_examples_and_explicit_role(self):
        source = [segment(1, "第一类为谷物，是主要热量来源。"),
                  segment(2, "第二类为动物食物，主要提供蛋白质。"),
                  segment(3, "第三类为蔬菜，主要提供纤维。")]
        chosen = choose_numbered_list(source)
        minutes = empty_minutes("zh")
        minutes["status"], minutes["review_required"] = "draft", True
        items = [("第一类为谷物，主要提供碳水化合物。", ["seg_0001"]),
                 ("第二类为动物食物，包括肉禽蛋鱼奶菜，主要提供蛋白质。", ["seg_0002"]),
                 ("第三类为蔬菜，主要提供纤维。", ["seg_0003"])]
        append_list_details(minutes, {"segments": source}, chosen, items)
        self.assertIn("热量来源", minutes["abstract"][0]["texts"]["zh"])
        self.assertNotIn("肉禽蛋鱼奶菜", minutes["abstract"][1]["texts"]["zh"])

    def test_validated_windows_resume_and_changed_source_recomputes_only_changed_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model, runtime = root / "model.gguf", root / "llama-completion"
            model.write_bytes(b"model-a")
            runtime.write_bytes(b"runtime-a")
            source = [segment(1, "第一段讨论测试范围。"), segment(2, "第二段讨论录音方式。")]
            paths = {"summary_runtime": {"path": str(runtime)},
                     "summary": {"path": str(model)}}
            config = {"summary": "llama_cpp_desktop", "summary_window_chars": 58,
                      "summary_skip_global_merge": True,
                      "summary_checkpoint_dir": str(root / "checkpoint")}
            calls = []

            def invoke(args, log, timeout):
                calls.append(str(log))
                ids = [line[:8] for line in args[args.index("-p") + 1].splitlines()
                       if line.startswith("seg_")]
                item = {"texts": {"zh": "讨论了测试内容。"}, "segment_ids": [ids[0]]}
                return SimpleNamespace(stdout=json.dumps({"abstract": [item], "topics": [],
                    "decisions": [], "action_items": [], "risks": [], "open_questions": []},
                    ensure_ascii=False))

            with patch("timely_record.command", side_effect=invoke):
                for iteration in range(3):
                    run = root / f"run-{iteration}"
                    run.mkdir()
                    if iteration == 2:
                        source[1]["text"] = "第二段讨论保存方式。"
                    (run / "transcript.json").write_text(json.dumps({"segments": source}, ensure_ascii=False))
                    summary_stage(run, config, paths, "zh", None, None)
                    self.assertEqual(len(read(run / "minutes.json")["abstract"]), 2)
            self.assertEqual(len(calls), 3)
            self.assertEqual(len(list((root / "checkpoint").glob("*.json"))), 3)

    def test_optional_list_timeout_keeps_validated_baseline_minutes(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            source = [segment(1, "第一阶段设计范围。"),
                      segment(2, "第二阶段编写代码。"),
                      segment(3, "第三阶段验收结果。")]
            (run / "transcript.json").write_text(json.dumps({"segments": source}, ensure_ascii=False))
            baseline = {"abstract": [{"texts": {"zh": "会议讨论了项目阶段。"},
                                      "segment_ids": ["seg_0001"]}],
                        "topics": [], "decisions": [], "action_items": [],
                        "risks": [], "open_questions": []}
            calls = []

            def invoke(args, log, timeout):
                calls.append(timeout)
                if len(calls) == 1:
                    return SimpleNamespace(stdout=json.dumps(baseline, ensure_ascii=False))
                raise DemoError("ENGINE_COMMAND_FAILED", "timed out")

            with patch("timely_record.command", side_effect=invoke):
                summary_stage(run, {"summary": "llama_cpp_desktop",
                                    "summary_numbered_list_recall": True},
                              {"summary_runtime": {"path": "runtime"},
                               "summary": {"path": "model"}}, "zh", None, None)
            minutes = read(run / "minutes.json")
            self.assertEqual([x["texts"]["zh"] for x in minutes["abstract"]],
                             ["会议讨论了项目阶段。"])
            self.assertEqual(minutes["decisions"], [])
            self.assertEqual(read(run / "summary_numbered_list_meta.json")["outcome"], "omitted")
            self.assertEqual(calls, [1800, 100])

    def test_failed_later_window_retries_without_recalculating_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model, runtime = root / "model", root / "runtime"
            model.write_bytes(b"m")
            runtime.write_bytes(b"r")
            config = {"summary": "llama_cpp_desktop", "summary_window_chars": 58,
                      "summary_skip_global_merge": True,
                      "summary_checkpoint_dir": str(root / "checkpoints")}
            paths = {"summary_runtime": {"path": str(runtime)},
                     "summary": {"path": str(model)}}
            transcript = {"segments": [segment(1, "第一段讨论测试范围。"),
                                       segment(2, "第二段讨论录音方式。")]}
            labels = []

            def invoke(args, log, timeout):
                labels.append(Path(log).stem)
                if len(labels) == 2:
                    raise DemoError("ENGINE_COMMAND_FAILED", "temporary native failure")
                source = args[args.index("-p") + 1]
                sid = "seg_0001" if "seg_0001" in source else "seg_0002"
                return SimpleNamespace(stdout=json.dumps({"abstract": [{"texts": {"zh":
                    "讨论了测试内容。"}, "segment_ids": [sid]}], "topics": [], "decisions": [],
                    "action_items": [], "risks": [], "open_questions": []}, ensure_ascii=False))

            with patch("timely_record.command", side_effect=invoke):
                for attempt in range(2):
                    run = root / f"attempt-{attempt}"
                    run.mkdir()
                    (run / "transcript.json").write_text(json.dumps(transcript, ensure_ascii=False))
                    if attempt == 0:
                        with self.assertRaises(DemoError):
                            summary_stage(run, config, paths, "zh", None, None)
                    else:
                        summary_stage(run, config, paths, "zh", None, None)
                        self.assertEqual(len(read(run / "minutes.json")["abstract"]), 2)
            self.assertEqual(labels, ["summary_001", "summary_002", "summary_002"])

    def test_corrupt_checkpoint_is_replaced_and_model_change_invalidates_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model, runtime = root / "model", root / "runtime"
            model.write_bytes(b"model-one")
            runtime.write_bytes(b"runtime")
            run = root / "run"
            run.mkdir()
            (run / "transcript.json").write_text(json.dumps({"segments": [segment(1,
                "讨论下一阶段的验收范围。")]}, ensure_ascii=False))
            config = {"summary": "llama_cpp_desktop", "summary_skip_global_merge": True,
                      "summary_checkpoint_dir": str(root / "checkpoint")}
            paths = {"summary_runtime": {"path": str(runtime)},
                     "summary": {"path": str(model)}}
            calls = []

            def invoke(args, log, timeout):
                calls.append(1)
                return SimpleNamespace(stdout=json.dumps({"abstract": [{"texts": {
                    "zh": "讨论了验收范围。"}, "segment_ids": ["seg_0001"]}],
                    "topics": [], "decisions": [], "action_items": [], "risks": [],
                    "open_questions": []}, ensure_ascii=False))

            with patch("timely_record.command", side_effect=invoke):
                summary_stage(run, config, paths, "zh", None, None)
                saved = next((root / "checkpoint").glob("*.json"))
                saved.write_text("{broken", encoding="utf-8")
                summary_stage(run, config, paths, "zh", None, None)
                self.assertEqual(len(calls), 2)
                self.assertIsInstance(read(saved), dict)
                summary_stage(run, config, paths, "zh", None, None)
                self.assertEqual(len(calls), 2)
                model.write_bytes(b"a different model file")
                summary_stage(run, config, paths, "zh", None, None)
                self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
