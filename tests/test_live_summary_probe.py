import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import live_summary_probe


class LiveSummaryProbeTest(unittest.TestCase):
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

            def fake_summary(run, config, paths, language, date, timezone):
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
