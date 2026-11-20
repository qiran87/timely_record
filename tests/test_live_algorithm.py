"""A1 structural fixtures; these do not measure ASR or diarization accuracy."""
import unittest

import numpy as np

from src.live_algorithm import (AlgorithmConfig, CanonicalFrameClock, LiveB5Config, LiveB6Config,
                                LiveOverloaded, PcmWindow, bounded_quiet_cut,
                                cleanup_candidates, confirmed_early_speaker_turn,
                                confirmed_group, readable_projection,
                                relation_candidate, speaker_evidence,
                                vad_absolute_range, verified_split_group)


class LiveAlgorithmTest(unittest.TestCase):
    def setUp(self):
        self.cfg = AlgorithmConfig()

    def test_confirmed_successor_can_reveal_early_turn_without_guessing_from_text(self):
        cfg = LiveB6Config()
        # The old channel has stopped; the new one dominates at a probability
        # below speaker_on, then becomes independently confirmed at the split.
        frames = ([(i, (.04, .04, .91)) for i in range(150)] +
                  [(i, (.40, .04, .03)) for i in range(150, 270)] +
                  [(i, (.85, .04, .02)) for i in range(270, 300)])
        self.assertEqual(confirmed_early_speaker_turn(
            frames, .01, 0, 270 * 160, 300 * 160,
            'speaker_3', 'speaker_1', cfg), 150 * 160)
        self.assertNotEqual(LiveB5Config().digest(), cfg.digest())

    def test_early_turn_abstains_on_short_burst_or_overlap(self):
        cfg = LiveB6Config()
        base = [(i, (.03, .03, .88)) for i in range(245)]
        short = base + [(i, (.42, .03, .02)) for i in range(245, 270)]
        self.assertIsNone(confirmed_early_speaker_turn(
            short, .01, 0, 270 * 160, 300 * 160,
            'speaker_3', 'speaker_1', cfg))
        overlap = base + [(i, (.62, .03, .64)) for i in range(245, 270)]
        self.assertIsNone(confirmed_early_speaker_turn(
            overlap, .01, 0, 270 * 160, 300 * 160,
            'speaker_3', 'speaker_1', cfg))

    def test_bounded_quiet_cut_keeps_a_contiguous_short_tail(self):
        pcm = np.ones(12 * 16000, dtype=np.float32) * .2
        pcm[9 * 16000:9 * 16000 + 4000] = 0
        cut = bounded_quiet_cut(pcm, 500, 10 * 16000)
        self.assertGreaterEqual(cut, 500 + 8 * 16000)
        self.assertLessEqual(cut, 500 + 10 * 16000)
        self.assertEqual(len(pcm[:cut - 500]) + len(pcm[cut - 500:]), len(pcm))
        self.assertLess(np.max(np.abs(pcm[cut - 500 - 1600:cut - 500 + 1600])), .01)

    def test_ring_wrap_and_hard_limit_preserve_referenced_pcm(self):
        ring = PcmWindow(160)
        ring.append(0, np.arange(100, dtype=np.float32))
        ring.release_before(80)
        ring.append(100, np.arange(100, 180, dtype=np.float32))
        np.testing.assert_array_equal(ring.read(80, 180), np.arange(80, 180, dtype=np.float32))
        with self.assertRaises(LiveOverloaded):
            ring.append(180, np.zeros(61, dtype=np.float32))
        with self.assertRaises(ValueError):
            ring.append(180, np.array([np.nan], dtype=np.float32))
        self.assertEqual(ring.end, 180)
        self.assertEqual(ring.start, 80)

    def test_frame_clock_rejects_rate_change_gap_and_drift(self):
        clock = CanonicalFrameClock()
        self.assertEqual(clock.accept(0, 0, 48000, 4800, 1600), (0, 1600))
        self.assertEqual(clock.accept(1, 4800, 48000, 4800, 1600), (1600, 3200))
        with self.assertRaises(ValueError):
            clock.accept(2, 9600, 44100, 4410, 1600)
        with self.assertRaises(ValueError):
            clock.accept(3, 9600, 48000, 4800, 1600)
        with self.assertRaises(ValueError):
            clock.accept(2, 9600, 48000, 4800, 1500)
        self.assertEqual(clock.accept(2, 9600, 48000, 4800, 1600), (3200, 4800))

    def test_sequential_a_b_a_keeps_unknown_in_joint_decode(self):
        frames = ([(n, (.9, .1)) for n in range(20)] +
                  [(n, (.1, .9)) for n in range(20, 40)] +
                  [(n, (.9, .1)) for n in range(40, 60)])
        evidence = speaker_evidence(frames, .01, 0, 9600, self.cfg)
        self.assertEqual(evidence["speaker_status"], "unknown")
        self.assertEqual(evidence["speaker_ids"], [])
        self.assertEqual(evidence["change_points"], [3200, 6400])
        group = confirmed_group("event_1", 0, 9600, "下一步做联调，对，联调", evidence, self.cfg)
        self.assertEqual(len(group["segments"]), 1)
        self.assertEqual(group["segments"][0]["flags"], ["multi_speaker_segment"])

    def test_short_noun_or_verb_interjection_remains_uncertain(self):
        for word in ("联调", "续签"):
            frames = ([(n, (.9, .1)) for n in range(20)] +
                      [(n, (.1, .9)) for n in range(20, 26)] +
                      [(n, (.9, .1)) for n in range(26, 50)])
            evidence = speaker_evidence(frames, .01, 0, 8000, self.cfg)
            self.assertEqual(evidence["speaker_status"], "unknown")
            self.assertEqual(evidence["flags"], ["short_interjection_uncertain"])
            self.assertEqual(evidence["micro_turn_candidates"][0]["speaker_candidate"], "speaker_2")
            group = confirmed_group("event_2", 0, 8000, "下一步做" + word, evidence, self.cfg)
            self.assertEqual(group["segments"][0]["raw_asr_text"], "下一步做" + word)

    def test_overlap_requires_simultaneous_acoustic_frames(self):
        frames = [(n, (.8, .8)) for n in range(25)]
        evidence = speaker_evidence(frames, .01, 0, 4000, self.cfg)
        self.assertEqual(evidence["speaker_status"], "overlap")
        self.assertEqual(evidence["speaker_ids"], ["speaker_1", "speaker_2"])
        self.assertEqual(evidence["flags"], ["text_attribution_uncertain"])

    def test_off_threshold_bridges_small_dip_but_not_missing_frames(self):
        frames = [(n, (.8, .1)) for n in range(8)]
        frames += [(n, (.4, .2)) for n in range(8, 12)]
        frames += [(n, (.8, .1)) for n in range(12, 25)]
        result = speaker_evidence(frames, .01, 0, 4000, self.cfg)
        self.assertEqual(result["speaker_status"], "assigned")
        self.assertEqual(result["speaker_ids"], ["speaker_1"])
        gap = frames[:8] + [(n + 20, probs) for n, probs in frames[8:]]
        result = speaker_evidence(gap, .01, 0, 8000, self.cfg)
        self.assertEqual(result["speaker_status"], "unknown")

    def test_compacted_probability_gap_forces_unknown(self):
        frames = [(n, (.9, .1)) for n in range(30)]
        result = speaker_evidence(frames, .01, 0, 4800, self.cfg,
                                  missing_ranges=[(1600, 1920)])
        self.assertEqual(result["speaker_status"], "unknown")
        self.assertEqual(result["flags"], ["speaker_evidence_gap"])

    def test_cleanup_hints_never_change_confirmed_or_readable_text(self):
        segment = {"segment_id": "s1", "raw_asr_text": "嗯，就是就是，下周交。三万，不，四万。"}
        hints = cleanup_candidates(segment)
        self.assertEqual([item["kind"] for item in hints], ["filler", "possible_repetition"])
        self.assertTrue(all(not item["applied"] for item in hints))
        self.assertEqual(readable_projection(segment)["cleaned_text"], segment["raw_asr_text"])
        alternate = {"segment_id": "s2", "raw_asr_text": "安排安排，继续讨论。"}
        self.assertEqual([item["kind"] for item in cleanup_candidates(alternate)],
                         ["possible_repetition"])
        self.assertEqual(readable_projection(alternate)["cleaned_text"], alternate["raw_asr_text"])

    def test_real_repetition_and_rejection_never_cleaned_or_inferred(self):
        cases = ["就是就是，下周交", "三万，不，四万", "不是，先用旧版", "对，联调"]
        evidence = {"speaker_ids": ["speaker_1"], "speaker_status": "assigned", "flags": []}
        for text in cases:
            segment = confirmed_group("event_3", 0, 8000, text, evidence, self.cfg)["segments"][0]
            readable = readable_projection(segment)
            self.assertEqual(readable["cleaned_text"], text)
            self.assertEqual(readable["edit_ops"], [])
        first = {"segment_id": "a", "raw_asr_text": "下一步做"}
        b = {"segment_id": "b", "raw_asr_text": "联调"}
        after = {"segment_id": "c", "raw_asr_text": "对，联调"}
        relation = relation_candidate(first, b, after)
        self.assertEqual(relation["adoption_status"], "unresolved")
        self.assertEqual(relation["type"], "unknown")
        self.assertEqual(relation["evidence_refs"], ["a", "b", "c"])
        self.assertTrue(relation["relation_id"].startswith("relation:"))

    def test_group_clock_and_source_identity(self):
        evidence = {"speaker_ids": [], "speaker_status": "unknown", "flags": []}
        group = confirmed_group("source:1", 17, 16017, "hello", evidence, self.cfg)
        self.assertEqual(group["segments"][0]["start_ms"], 1)
        self.assertEqual(group["segments"][0]["end_ms"], 1002)
        self.assertEqual(group["algorithm_config_sha256"], self.cfg.digest())
        with self.assertRaises(ValueError):
            confirmed_group("source:2", 0, 8*16000+1, "x", evidence, self.cfg)

    def test_vad_reset_clock_uses_epoch_not_local_zero(self):
        self.assertEqual(vad_absolute_range(8*16000, 960, 16000, 8*16000),
                         (8*16000, 9*16000+960))
        self.assertEqual(vad_absolute_range(0, 7136, 16000), (7136, 23136))

    def test_verified_a_b_a_preserves_b_and_real_a_repetition(self):
        parts = []
        for a, b, speaker, text in ((0, 16000, "speaker_1", "下一步做"),
                                    (16000, 20000, "speaker_2", "联调"),
                                    (20000, 32000, "speaker_1", "对，联调")):
            parts.append({"sample_start": a, "sample_end": b,
                          "speaker_evidence": {"speaker_status": "assigned",
                                               "speaker_ids": [speaker]},
                          "independent_asr_text": text})
        group = verified_split_group("event_1", 0, 32000, "下一步做联调对联调", parts, self.cfg)
        self.assertIsNotNone(group)
        self.assertEqual([x["speaker_ids"] for x in group["segments"]],
                         [["speaker_1"], ["speaker_2"], ["speaker_1"]])
        self.assertEqual([x["raw_asr_text"] for x in group["segments"]],
                         ["下一步做", "联调", "对，联调"])
        self.assertIsNone(verified_split_group("event_1", 0, 32000,
                                               "下一步做联调", parts, self.cfg))
        parts[1]["speaker_evidence"]["speaker_status"] = "unknown"
        self.assertIsNone(verified_split_group("event_1", 0, 32000,
                                               "下一步做联调对联调", parts, self.cfg))


if __name__ == "__main__":
    unittest.main()
