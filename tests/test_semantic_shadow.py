import unittest
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.claim_grammar import grammar
from src.claim_evidence import build_source_index
from src import semantic_shadow
from src.semantic_shadow import exact_model_json, target_windows


class SemanticShadowTest(unittest.TestCase):
    def test_parser_accepts_only_one_complete_object_and_known_runner_suffix(self):
        self.assertEqual(exact_model_json('{"items":[],"lexical_choices":[]} [end of text]'),
                         {"items": [], "lexical_choices": []})
        for raw in ('{"items":[]} {"items":[]}',
                    '{"items":[]} unexpected', '{"items":'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                exact_model_json(raw)

    def test_windows_never_truncate_a_source_unit(self):
        units = {str(i): {"text": "语" * 100} for i in range(20)}
        windows = target_windows(units, 1000)
        self.assertEqual([item for window in windows for item in window], list(units))
        with self.assertRaises(ValueError):
            target_windows({"one": {"text": "语" * 900}}, 1000)

    def test_grammar_binds_source_unit_ids_and_empty_lexical_choices(self):
        value = grammar(["a" * 64])
        self.assertIn("a" * 64, value)
        self.assertIn('"\\\"lexical_choices\\\""', value)
        with self.assertRaises(ValueError):
            grammar(["not-a-hash"])

    def test_real_execution_shell_keeps_parent_immutable_and_rejects_bad_quote(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            parent = root / "parent"
            parent.mkdir()
            runtime, model = root / "runtime", root / "model"
            runtime.write_bytes(b"runtime")
            model.write_bytes(b"model")
            source = {"schema_version": "1.0", "input_sha256": "a" * 64,
                      "duration_ms": 1000, "segments": [{"id": "seg_0001", "text": "如果条件满足再讨论。",
                      "start_ms": 0, "end_ms": 1000, "speaker_ids": [],
                      "speaker_status": "unknown", "language": "mixed", "flags": []}]}
            refs = {"seg_0001": {"session_id": "session_1", "segment_id": "event_1:1"}}
            manifest = {"run_id": "run_1", "text_input_hash": "a" * 64}
            semantic_shadow.core.dump(parent / "summary_input.json", source)
            original = (parent / "summary_input.json").read_bytes()
            unit = next(iter(build_source_index(source, refs).values()))

            def output(quote):
                item = {"id": "item_1", "kind": "question", "text": "条件是否满足？",
                        "refs": [{"unit_id": unit["unit_id"], "char_start": 0,
                                  "char_end": len(unit["text"]), "quote": quote,
                                  "source_hash": unit["source_hash"]}],
                        "polarity": "unknown", "modality": "question",
                        "condition": None, "owner": None, "due": None,
                        "uncertain_slots": []}
                return SimpleNamespace(stdout=json.dumps({"items": [item],
                    "lexical_choices": []}, ensure_ascii=False) + " [end of text]")

            with patch.object(semantic_shadow, "_load_frozen_parent", return_value=(manifest, source, refs)), \
                 patch.object(semantic_shadow.core, "command", return_value=output(unit["text"])):
                result = semantic_shadow.execute(parent, root / "good", runtime, model)
            self.assertEqual(result["projected_count"], 1)
            self.assertEqual((parent / "summary_input.json").read_bytes(), original)
            self.assertTrue((root / "good/meeting_minutes.md").is_file())
            with patch.object(semantic_shadow, "_load_frozen_parent", return_value=(manifest, source, refs)), \
                 patch.object(semantic_shadow.core, "command", return_value=output("错引文")):
                with self.assertRaisesRegex(ValueError, "quote"):
                    semantic_shadow.execute(parent, root / "bad", runtime, model)
            self.assertFalse((root / "bad/meeting_minutes.md").exists())
            with self.assertRaisesRegex(ValueError, "deadline"):
                semantic_shadow.execute(parent, root / "invalid", runtime, model,
                                        max_window_seconds=0)


if __name__ == "__main__":
    unittest.main()
