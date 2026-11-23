from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from vibevoice_candidate_review import chunk_risk, mapped_native_chunks, select_risky_chunks, word_chunk


class VibeVoiceReviewTest(unittest.TestCase):
    def test_carried_speaker_alone_does_not_trigger_review(self):
        chunk = {"target_seconds": [0, 2.93], "spans": [{"speaker": "speaker_1", "text": "你好"}],
                 "flags": ["speaker_carried"]}
        self.assertEqual(chunk_risk(chunk, None, [], {}), [])

    def test_unmapped_native_and_acoustic_ids_stay_distinct(self):
        chunks = [{"spans": [{"speaker": "speaker_1", "text": "你好"}]}]
        self.assertEqual(mapped_native_chunks(chunks, {})[0]["spans"][0]["speaker"],
                         "vibe_speaker_1")

    def test_word_projection_preserves_original_text_bytes(self):
        chunk = {"spans": [{"speaker": "speaker_1", "text": "你好，"},
                            {"speaker": "speaker_2", "text": "嗯。"}],
                 "target_seconds": [0, 2.93]}
        words = [
            {"char_byte_start": 0, "char_byte_end": len("你好，".encode()),
             "canonical_sample_start": 0, "canonical_sample_end": 12000,
             "speaker_status": "assigned", "speaker_ids": ["speaker_1"]},
            {"char_byte_start": len("你好，".encode()),
             "char_byte_end": len("你好，嗯。".encode()),
             "canonical_sample_start": 12000, "canonical_sample_end": 20000,
             "speaker_status": "overlap", "speaker_ids": []},
        ]
        projected = word_chunk(chunk, words)
        self.assertEqual("".join(item["text"] for item in projected["spans"]), "你好，嗯。")
        self.assertIsNone(projected["spans"][1]["speaker"])

    def test_short_turn_keeps_reserved_review_budget(self):
        chunks = [{"chunk_index": n, "target_seconds": [60 + n * 2, 62 + n * 2],
                   "spans": [{"speaker": "speaker_1", "text": "常规内容"}]}
                  for n in range(4)]
        chunks[3]["spans"].append({"speaker": "speaker_2", "text": "嗯"})
        risks = [["native_acoustic_disagreement"], ["native_acoustic_disagreement"],
                 ["native_acoustic_disagreement"], ["native_speaker_change_inside_chunk"]]
        self.assertEqual(select_risky_chunks(chunks, risks, 3), [0, 3])

    def test_overlap_and_later_short_reply_use_separate_slots(self):
        chunks = [
            {"chunk_index": 21, "target_seconds": [61, 64],
             "spans": [{"speaker": "speaker_1", "text": "普通分歧"}]},
            {"chunk_index": 26, "target_seconds": [76, 79],
             "spans": [{"speaker": "speaker_1", "text": "前句"},
                        {"speaker": "speaker_2", "text": "就你"}]},
            {"chunk_index": 28, "target_seconds": [82, 85],
             "spans": [{"speaker": "speaker_1", "text": "前句"},
                        {"speaker": "speaker_2", "text": "啊"}]},
        ]
        risks = [["native_acoustic_disagreement"], ["acoustic_overlap"], ["acoustic_overlap"]]
        self.assertEqual(select_risky_chunks(chunks, risks, 3), [21, 26, 28])

    def test_internal_speaker_change_is_risky(self):
        chunk = {"target_seconds": [80, 82.93], "flags": [],
                 "spans": [{"speaker": "speaker_1", "text": "你好"},
                            {"speaker": "speaker_2", "text": "嗯"}]}
        self.assertIn("native_speaker_change_inside_chunk", chunk_risk(chunk, None, [], {}))


if __name__ == "__main__":
    unittest.main()
