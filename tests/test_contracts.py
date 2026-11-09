import json
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from timely_record import DemoError, dump, export, make_chunks, validate_minutes, validate_transcript
from evaluate import edits, tokens, diarization_metrics
from summary_grammar import grammar


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.transcript = {
            "schema_version": "1.0", "input_sha256": "x", "duration_ms": 5000,
            "segments": [{"id": "seg_0001", "start_ms": 100, "end_ms": 2000,
                          "speaker_ids": ["speaker_1"], "speaker_status": "assigned",
                          "language": "zh", "text": "下周完成第一版。", "flags": []}],
        }
        self.minutes = {
            "schema_version": "1.0", "status": "draft", "languages": ["zh", "en"],
            "abstract": [], "topics": [], "decisions": [],
            "action_items": [{"claim_id": "claim_0001", "task_texts": {"zh": "完成第一版", "en": "Finish the first version"},
                              "owner_text": None, "due_date_text": "下周", "due_date_iso": None,
                              "segment_ids": ["seg_0001"]}],
            "risks": [], "open_questions": [], "review_required": True,
        }

    def test_transcript_rejects_false_speaker_assignment(self):
        self.transcript["segments"][0]["speaker_status"] = "overlap"
        with self.assertRaises(DemoError):
            validate_transcript(self.transcript)

    def test_minutes_rejects_missing_evidence(self):
        self.minutes["action_items"][0]["segment_ids"] = ["seg_9999"]
        with self.assertRaises(DemoError) as ctx:
            validate_minutes(self.minutes, self.transcript, "bilingual")
        self.assertEqual(ctx.exception.code, "EVIDENCE_REF_INVALID")

    def test_three_documents_and_anchor_links(self):
        with tempfile.TemporaryDirectory() as d:
            run, out = Path(d) / "run", Path(d) / "out"
            run.mkdir()
            dump(run / "transcript.json", self.transcript)
            dump(run / "minutes.json", self.minutes)
            manifest = {"input": "/tmp/test.m4a", "pipeline": "mobile", "target": "host",
                        "config_id": "mobile-v1", "summary_lang": "bilingual", "output_contract_version": 2}
            hashes = export(run, out, manifest)
            self.assertEqual(set(hashes), {"meeting_transcript.md", "meeting_readable_transcript.md", "meeting_minutes.md"})
            self.assertIn('<a id="seg_0001"></a>', (out / "meeting_transcript.md").read_text())
            readable = (out / "meeting_readable_transcript.md").read_text()
            self.assertIn("[00:00:00.100–00:00:02.000] speaker_1", readable)
            self.assertIn("./meeting_transcript.md#seg_0001", readable)
            self.assertIn("./meeting_transcript.md#seg_0001", (out / "meeting_minutes.md").read_text())
            blocks = json.loads((run / "readable_blocks.v1.json").read_text())
            self.assertEqual(blocks["schema_version"], "readable_blocks.v1")
            self.assertEqual(blocks["blocks"][0]["source_seg_ids"], ["seg_0001"])
            self.assertEqual(blocks["blocks"][0]["text"], self.transcript["segments"][0]["text"])
            with self.assertRaises(DemoError):
                export(run, out, manifest)

    def test_no_speech_exports_three_explicit_documents(self):
        with tempfile.TemporaryDirectory() as d:
            run, out = Path(d) / "run", Path(d) / "out"
            run.mkdir()
            self.transcript["segments"] = []
            self.minutes.update(status="no_speech", action_items=[], review_required=False)
            dump(run / "transcript.json", self.transcript)
            dump(run / "minutes.json", self.minutes)
            manifest = {"input": "/tmp/silence.wav", "pipeline": "mobile", "target": "host",
                        "config_id": "mobile-v1", "summary_lang": "bilingual", "output_contract_version": 2}
            self.assertEqual(len(export(run, out, manifest)), 3)
            self.assertEqual(json.loads((run / "readable_blocks.v1.json").read_text())["blocks"], [])
            for p in out.iterdir():
                self.assertIn("未检测到语音", p.read_text())

    def test_metrics_exact_match(self):
        self.assertEqual(edits(tokens("我们好", "cer"), tokens("我们好", "cer")), 0)
        refs = {"speaker_turns": [{"start_ms": 0, "end_ms": 1000, "speaker_id": "A"}]}
        hyps = {"turns": [{"start_ms": 0, "end_ms": 1000, "speaker_id": "speaker_2"}]}
        self.assertEqual(diarization_metrics(refs, hyps, 1000)["der"], 0)

    def test_single_language_grammar(self):
        self.assertIn('\\\"zh\\\"', grammar(["zh"]))
        self.assertNotIn('\\\"en\\\"', grammar(["zh"]))
        bounded = grammar(["zh"], ["seg_0002"])
        self.assertIn('seg_0002', bounded)
        self.assertNotIn('seg_0001', bounded)

    def test_long_region_chunks_cover_tail_without_core_gap(self):
        chunks = make_chunks([{"start_ms": 400, "end_ms": 33400}])
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0]["core_start_ms"], 400)
        self.assertEqual(chunks[-1]["core_end_ms"], 33400)
        self.assertTrue(all(a["core_end_ms"] == b["core_start_ms"] for a, b in zip(chunks, chunks[1:])))
        self.assertTrue(all(c["start_ms"] <= c["core_start_ms"] < c["core_end_ms"] <= c["end_ms"] for c in chunks))


if __name__ == "__main__":
    unittest.main()
