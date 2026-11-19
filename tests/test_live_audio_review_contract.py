import json
import tempfile
import unittest
import uuid
import wave
from pathlib import Path

from src.live_audio_review_contract import digest, inspect_archive_handoff, managed_path


class LiveAudioReviewContractTest(unittest.TestCase):
    def fixture(self, root: Path, source_rate=44100):
        job, run, session = (str(uuid.uuid4()) for _ in range(3))
        parent_dir = root / "runs" / job / run
        output_dir = root / "outputs" / job / run
        parent_dir.mkdir(parents=True)
        output_dir.mkdir(parents=True)
        wav = output_dir / "meeting_recording.wav"
        with wave.open(str(wav), "wb") as stream:
            stream.setparams((1, 2, 48000, 48000, "NONE", "not compressed"))
            stream.writeframes(bytes(48000 * 2))
        transcript = {"text_input_hash": "a" * 64,
                      "capture_sessions": [{"capture_index": 1, "session_id": session}],
                      "segments": [{"session_id": session, "id": "event_1:1",
                                    "canonical_sample_start": 0, "canonical_sample_end": 16000}]}
        (parent_dir / "transcript.json").write_text(json.dumps(transcript), encoding="utf-8")
        parent = {"job_id": job, "run_id": run, "text_input_hash": "a" * 64,
                  "status": "completed", "artifact_hashes": {
                      "transcript.json": digest(parent_dir / "transcript.json")}}
        (parent_dir / "run_manifest.json").write_text(json.dumps(parent), encoding="utf-8")
        rel = f"outputs/{job}/{run}/audio_archive.v1.json"
        archive = {"schema_version": "audio_archive.v1", "job_id": job,
                   "audio_policy": "archived", "complete": True,
                   "wav_relpath": f"outputs/{job}/{run}/meeting_recording.wav",
                   "wav_size_bytes": wav.stat().st_size, "wav_sha256": digest(wav),
                   "sample_rate": 48000, "channels": 1, "sample_format": "s16le",
                   "sessions": [{"session_id": session, "capture_index": 1,
                                 "source_sample_rate": source_rate, "source_samples": source_rate,
                                 "output_sample_start": 0, "output_sample_end": 48000,
                                 "gap_ranges": []}]}
        archive_path = root / rel
        archive_path.write_text(json.dumps(archive), encoding="utf-8")
        request = {"schema_version": "live.audio_review.request.experimental.v1",
                   "job_id": job, "parent_run_id": run,
                   "parent_text_input_hash": "a" * 64,
                   "archive_manifest_relpath": rel,
                   "archive_manifest_sha256": digest(archive_path),
                   "review_policy_sha256": "0" * 64}
        return request, archive_path, wav

    def test_44k_and_96k_clock_map_to_one_verified_wav(self):
        for rate in (44100, 48000, 96000):
            with self.subTest(rate=rate), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                request, _, _ = self.fixture(root, rate)
                report = inspect_archive_handoff(request, root)
                self.assertEqual(report["review_status"], "mapping_only_no_acoustic_candidate")
                self.assertEqual(report["mapped_segments"][0]["wav_sample_end"], 48000)
                self.assertEqual(report["session_count"], 1)

    def test_two_paused_capture_sessions_keep_separate_wav_offsets(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            request, archive_path, wav = self.fixture(root)
            second = str(uuid.uuid4())
            parent_dir = root / "runs" / request["job_id"] / request["parent_run_id"]
            transcript_path = parent_dir / "transcript.json"
            transcript = json.loads(transcript_path.read_text())
            transcript["capture_sessions"].append({"capture_index": 2, "session_id": second})
            transcript["segments"].append({"session_id": second, "id": "event_2:1",
                                           "canonical_sample_start": 0,
                                           "canonical_sample_end": 16000})
            transcript_path.write_text(json.dumps(transcript), encoding="utf-8")
            parent_path = parent_dir / "run_manifest.json"
            parent = json.loads(parent_path.read_text())
            parent["artifact_hashes"]["transcript.json"] = digest(transcript_path)
            parent_path.write_text(json.dumps(parent), encoding="utf-8")
            with wave.open(str(wav), "wb") as stream:
                stream.setparams((1, 2, 48000, 96000, "NONE", "not compressed"))
                stream.writeframes(bytes(96000 * 2))
            archive = json.loads(archive_path.read_text())
            archive["wav_size_bytes"] = wav.stat().st_size
            archive["wav_sha256"] = digest(wav)
            archive["sessions"].append({"session_id": second, "capture_index": 2,
                                         "source_sample_rate": 44100, "source_samples": 44100,
                                         "output_sample_start": 48000, "output_sample_end": 96000,
                                         "gap_ranges": []})
            archive_path.write_text(json.dumps(archive), encoding="utf-8")
            request["archive_manifest_sha256"] = digest(archive_path)
            report = inspect_archive_handoff(request, root)
            self.assertEqual(report["session_count"], 2)
            self.assertEqual(report["mapped_segments"][0]["wav_sample_start"], 0)
            self.assertEqual(report["mapped_segments"][1]["wav_sample_start"], 48000)

    def test_hash_and_symlink_and_partial_archive_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            request, archive_path, wav = self.fixture(root)
            wav.write_bytes(wav.read_bytes() + b"damage")
            with self.assertRaisesRegex(ValueError, "WAV size or hash"):
                inspect_archive_handoff(request, root)
            archive = json.loads(archive_path.read_text())
            archive["complete"] = False
            archive_path.write_text(json.dumps(archive), encoding="utf-8")
            request["archive_manifest_sha256"] = digest(archive_path)
            with self.assertRaisesRegex(ValueError, "incomplete"):
                inspect_archive_handoff(request, root)
            link = root / "alias.json"
            link.symlink_to(archive_path)
            with self.assertRaisesRegex(ValueError, "Symlink"):
                managed_path(root, "alias.json")


if __name__ == "__main__":
    unittest.main()
