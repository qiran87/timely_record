import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import live_summary_probe


class LiveSummaryProbeTest(unittest.TestCase):
    def test_frozen_live_summary_binds_source_and_rejects_speaker_drift(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            parent = root / "parent"
            parent.mkdir()
            runtime = root / "runtime"
            model = root / "model"
            runtime.write_bytes(b"runtime")
            model.write_bytes(b"model")
            source = {"schema_version": "1.0", "input_sha256": "a" * 64,
                      "duration_ms": 2000, "segments": [{"id": "seg_0001", "start_ms": 0,
                      "end_ms": 2000, "speaker_ids": ["speaker_1"],
                      "speaker_status": "assigned", "text": "确认后再提交。", "language": "mixed",
                      "flags": []}]}
            transcript = {"schema_version": "2.0", "text_input_hash": "a" * 64,
                          "segments": [{"id": "event_00001:1", "session_id": "session_1",
                          "raw_asr_text": "确认后再提交。", "start_ms": 0, "end_ms": 2000,
                          "speaker_ids": ["speaker_1"], "speaker_status": "assigned"}]}
            live_summary_probe.core.dump(parent / "summary_input.json", source)
            live_summary_probe.core.dump(parent / "transcript.json", transcript)
            live_summary_probe.core.dump(parent / "minutes.json", {"status": "draft"})
            live_summary_probe.core.dump(parent / "readable_blocks.v2.json", {"blocks": []})
            hashes = {name: live_summary_probe._sha256(parent / name) for name in
                      ("transcript.json", "minutes.json", "readable_blocks.v2.json")}
            live_summary_probe.core.dump(parent / "run_manifest.json", {
                "status": "completed", "run_id": "run_1", "text_input_hash": "a" * 64,
                "artifact_hashes": hashes})

            def fake_summary(run, config, paths, language, date, timezone, profile):
                self.assertEqual(profile, "a1")
                self.assertEqual(live_summary_probe.core.read(run / "transcript.json"), source)
                minutes = live_summary_probe.core.empty_minutes(language)
                minutes["status"] = "draft"
                minutes["review_required"] = True
                minutes["topics"] = [{"claim_id": "claim_0001", "texts": {"zh": "需先确认"},
                                      "segment_ids": ["seg_0001"]}]
                live_summary_probe.core.dump(run / "minutes_pre_filter.json", minutes)
                live_summary_probe.core.dump(run / "minutes.json", minutes)

            with patch.object(live_summary_probe.core, "summary_stage", side_effect=fake_summary):
                result = live_summary_probe.run_frozen_live_summary(parent, root / "work", "zh",
                    "a1", runtime, model)
            self.assertEqual(result["parent_asset_identity"], "unknown")
            self.assertIn("session_1 / event_00001:1", (root / "work/meeting_minutes.md").read_text())
            filtered = live_summary_probe.refilter_frozen_live_summary(parent, root / "work",
                                                                        root / "refiltered")
            self.assertEqual(filtered["filter_profile"], "a1b")
            self.assertEqual((root / "work/meeting_minutes.md").read_text(),
                             (root / "refiltered/meeting_minutes.md").read_text())

            source["segments"][0]["speaker_ids"] = ["speaker_2"]
            live_summary_probe.core.dump(parent / "summary_input.json", source)
            with self.assertRaisesRegex(ValueError, "Parent source mismatch"):
                live_summary_probe.run_frozen_live_summary(parent, root / "rejected", "zh",
                    "a1", runtime, model)
            self.assertFalse((root / "rejected").exists())

    def test_summary_receives_confirmed_text_only_and_no_audio_is_created(self):
        report = {"schema_version": "live.probe.v1", "experimental": True,
                  "status": "completed",
                  "source_audio_sha256": "a" * 64, "metrics": {"audio_ms": 1000},
                  "groups": [{"segments": [{"segment_id": "event_1:1",
                                            "start_ms": 0, "end_ms": 1000,
                                            "raw_asr_text": "先做联调",
                                            "speaker_ids": ["speaker_1"],
                                            "speaker_status": "assigned", "flags": []}]}]}
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder) / "summary"

            def fake_summary(run, config, paths, language, date, timezone, prompt_profile):
                self.assertEqual(prompt_profile, "baseline")
                transcript = live_summary_probe.core.read(run / "transcript.json")
                self.assertEqual([x["text"] for x in transcript["segments"]], ["先做联调"])
                result = live_summary_probe.core.empty_minutes(language)
                result["status"] = "draft"
                result["review_required"] = True
                live_summary_probe.core.dump(run / "minutes.json", result)

            with patch.object(live_summary_probe.core, "summary_stage", side_effect=fake_summary):
                result = live_summary_probe.run_summary_probe(report, work)
            self.assertEqual(result["transcript_segments"], 1)
            self.assertEqual(result["minutes_status"], "draft")
            self.assertEqual([x.name for x in work.iterdir()], ["transcript.json", "minutes.json"])


if __name__ == "__main__":
    unittest.main()
