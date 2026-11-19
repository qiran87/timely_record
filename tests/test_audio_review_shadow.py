import tempfile
import unittest
import wave
from pathlib import Path

from src.audio_review_shadow import choose_boundary_windows, read_window


class AudioReviewShadowTest(unittest.TestCase):
    def test_windows_stay_in_session_and_obey_per_minute_budget(self):
        mapping = {"mapped_segments": [
            {"session_id": "s1", "segment_id": f"e{i}",
             "canonical_sample_end": (i + 1) * 8 * 16000,
             "wav_sample_start": i * 8 * 48000,
             "wav_sample_end": (i + 1) * 8 * 48000}
            for i in range(6)] + [
            {"session_id": "s2", "segment_id": "e6", "canonical_sample_end": 16000,
             "wav_sample_start": 6 * 8 * 48000, "wav_sample_end": 6 * 8 * 48000 + 48000}]}
        transcript = {"segments": [
            {"session_id": item["session_id"], "id": item["segment_id"],
             "speaker_status": "unknown", "flags": []}
            for item in mapping["mapped_segments"]]}
        archive = {"sessions": [
            {"session_id": "s1", "capture_index": 1,
             "output_sample_start": 0, "output_sample_end": 6 * 8 * 48000},
            {"session_id": "s2", "capture_index": 2,
             "output_sample_start": 6 * 8 * 48000,
             "output_sample_end": 6 * 8 * 48000 + 48000}]}
        selected = choose_boundary_windows(mapping, transcript, archive, max_windows=10,
                                           max_extra_seconds_per_minute=6)
        self.assertEqual(len(selected), 2)
        self.assertTrue(all(item["session_id"] == "s1" for item in selected))
        self.assertTrue(all(item["wav_sample_end"] - item["wav_sample_start"] == 3 * 48000
                            for item in selected))
        self.assertEqual(choose_boundary_windows(mapping, transcript, archive, max_windows=0), [])

        # A bounded review of a longer meeting spreads its first pass across
        # capture minutes instead of taking only early boundaries.
        long_mapping = {"mapped_segments": [
            {"session_id": "s1", "segment_id": f"l{i}",
             "canonical_sample_end": (i + 1) * 8 * 16000,
             "wav_sample_start": i * 8 * 48000,
             "wav_sample_end": (i + 1) * 8 * 48000}
            for i in range(24)]}
        long_transcript = {"segments": [
            {"session_id": "s1", "id": item["segment_id"],
             "speaker_status": "unknown", "flags": []}
            for item in long_mapping["mapped_segments"]]}
        long_archive = {"sessions": [{"session_id": "s1", "capture_index": 1,
                         "output_sample_start": 0, "output_sample_end": 24 * 8 * 48000}]}
        spread = choose_boundary_windows(long_mapping, long_transcript, long_archive,
                                         max_windows=3)
        self.assertEqual([item["canonical_boundary_sample"] // (60 * 16000)
                          for item in spread], [0, 1, 2])

    def test_wav_window_is_bounded_and_resampled(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sound.wav"
            with wave.open(str(path), "wb") as writer:
                writer.setparams((1, 2, 48000, 48000, "NONE", "not compressed"))
                writer.writeframes(bytes(48000 * 2))
            with wave.open(str(path), "rb") as wav:
                self.assertEqual(len(read_window(wav, 0, 48000)), 16000)
                with self.assertRaises(ValueError):
                    read_window(wav, 0, 48001)


if __name__ == "__main__":
    unittest.main()
