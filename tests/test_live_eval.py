import json
import unittest

from src.live_eval import _speaker_score, eval_units_v1, evaluate


class LiveEvaluationTest(unittest.TestCase):
    def test_mixed_language_axes_do_not_drop_latin_or_numbers(self):
        self.assertEqual(eval_units_v1("药量 ABC １２.５mg"), {
            "han_characters": ["药", "量"],
            "latin_words": ["abc", "mg"],
            "number_spans": ["12", "5"]})

    def test_overlapping_truth_speakers_are_scored_as_two_voices(self):
        truth = [{"sample_start": 0, "sample_end": 16000,
                  "speaker_ids": ["person_a", "person_b"]}]
        predicted = [{"sample_start": 0, "sample_end": 16000,
                      "speaker_ids": ["speaker_1", "speaker_2"],
                      "speaker_status": "overlap"}]
        result = _speaker_score(truth, predicted)
        self.assertEqual(result["overlap_samples"], 16000)
        self.assertEqual(result["overlap_error_rate"], 0)
        predicted[0]["speaker_ids"] = ["speaker_1"]
        self.assertEqual(_speaker_score(truth, predicted)["overlap_error_rate"], 1)

    def test_missing_preview_counts_as_infinite_and_unknown_speaker_as_error(self):
        report = {"schema_version": "live.probe.v1", "experimental": True,
                  "status": "completed",
                  "source_audio_sha256": "a" * 64, "mode": "B1",
                  "groups": [{"segments": [{"sample_start": 0, "sample_end": 16000,
                                            "raw_asr_text": "联调 hello", "speaker_ids": [],
                                            "speaker_status": "unknown"}]}],
                  "events": [],
                  "metrics": {"audio_ms": 1000, "final_visible_lag_ms": [100],
                              "preview_target_shown_elapsed_ms": [None],
                              "max_pcm_samples": 16000, "max_input_queue_frames": 1,
                              "nemo_copy_bytes": 4000, "nemo_missing_frames": 0,
                              "realtime_factor": 1.0}}
        annotations = {"schema_version": "live.annotations.v1",
                       "canonical_sample_rate": 16000,
                       "source_audio_sha256": "a" * 64,
                       "independent_reviewers": ["reviewer_one"],
                       "segments": [{"sample_start": 0, "sample_end": 16000,
                                     "text": "联调 hello", "speaker_id": "speaker_a",
                                     "tags": ["completion"]}],
                       "preview_targets": [{"sample_end": 12000, "text": "联调", "language": "zh"}]}
        result = evaluate(report, annotations)
        self.assertEqual(result["transcript"]["zh"]["error_rate"], 0)
        self.assertEqual(result["transcript"]["en"]["error_rate"], 0)
        self.assertEqual(result["transcript_axes"]["normalization_version"], "eval_normalization.v1")
        self.assertEqual(result["transcript_axes"]["han_characters"]["reference_units"], 2)
        self.assertEqual(result["transcript_axes"]["latin_words"]["reference_units"], 1)
        self.assertEqual(result["speaker"]["speaker_error_rate"], 1)
        self.assertEqual(result["preview"]["p95_ms"], "+Infinity")
        self.assertFalse(result["quality_gate_eligible"])
        json.dumps(result, allow_nan=False)

    def test_audio_hash_must_match(self):
        with self.assertRaises(ValueError):
            evaluate({"schema_version": "live.probe.v1", "experimental": True,
                      "status": "completed",
                      "source_audio_sha256": "a"},
                     {"schema_version": "live.annotations.v1", "canonical_sample_rate": 16000,
                      "source_audio_sha256": "b"})

    def test_looped_stress_report_cannot_claim_human_quality(self):
        with self.assertRaisesRegex(ValueError, "Looped stress"):
            evaluate({"schema_version": "live.probe.v1", "experimental": True,
                      "status": "completed", "loop_source": True}, {})


if __name__ == "__main__":
    unittest.main()
