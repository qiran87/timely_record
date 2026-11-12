import json
import tempfile
import unittest
from pathlib import Path

from src.live_journal import JournalError, JournalWriter, ZERO_HASH, read_prefix


class LiveJournalTests(unittest.TestCase):
    def test_durable_prefix_and_non_self_referential_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "runs" / "live_transcript.journal.v1.jsonl"
            with JournalWriter(path) as writer:
                first = writer.append("started", {"session_id": "session"})
                final = writer.append("final", {"segments": [{"segment_id": "s1", "raw_asr_text": "你好"}]})
                stopped = writer.append("stopped", {"reason_code": "USER_PAUSED",
                                                     "previous_seq": final["seq"],
                                                     "previous_hash": final["entry_hash"]})
            prefix = read_prefix(path)
            self.assertFalse(prefix["damaged"])
            self.assertEqual(prefix["seq"], 3)
            self.assertEqual(prefix["hash"], stopped["entry_hash"])
            self.assertEqual(first["prev_hash"], ZERO_HASH)
            self.assertNotEqual(stopped["payload"]["previous_hash"], stopped["entry_hash"])

    def test_corruption_stops_at_first_bad_line(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "journal.jsonl"
            with JournalWriter(path) as writer:
                writer.append("started", {})
                writer.append("final", {"segments": [{"raw_asr_text": "kept"}]})
            path.write_bytes(path.read_bytes() + b'{"seq":3')
            prefix = read_prefix(path)
            self.assertTrue(prefix["damaged"])
            self.assertEqual(prefix["seq"], 2)
            self.assertEqual(prefix["entries"][-1]["payload"]["segments"][0]["raw_asr_text"], "kept")

    def test_reject_audio_and_duplicate_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "journal.jsonl"
            with JournalWriter(path) as writer:
                with self.assertRaises(JournalError):
                    writer.append("final", {"pcm": [1, 2]})
                writer.append("started", {})
            with self.assertRaises(JournalError):
                JournalWriter(path)


if __name__ == "__main__":
    unittest.main()
