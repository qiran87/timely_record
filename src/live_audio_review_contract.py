"""Read-only archive handoff checks for a future S3 audio-review worker.

This module maps confirmed 16 kHz segment spans to a verified 48 kHz WAV.
It neither starts a second ASR model nor changes published meeting results.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from math import ceil, floor
from pathlib import Path, PurePosixPath
import re
import wave

HEX64 = re.compile(r"^[0-9a-f]{64}$")


def digest(path: Path) -> str:
    h = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def managed_path(root: Path, relpath: str) -> Path:
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise ValueError("Invalid managed root")
    if not isinstance(relpath, str):
        raise ValueError("Managed path must be relative")
    pure = PurePosixPath(relpath)
    if (pure.is_absolute() or not pure.parts or any(part in (".", "..", "") for part in pure.parts) or
            "\\" in relpath or relpath.startswith("~")):
        raise ValueError("Unsafe managed relative path")
    path = root
    for part in pure.parts:
        path /= part
        if path.is_symlink():
            raise ValueError("Symlink in managed path")
    if not path.is_file():
        raise ValueError("Managed file missing")
    return path


def inspect_archive_handoff(request: dict, managed_root: Path, *, clock_tolerance_samples: int = 16) -> dict:
    required = {"schema_version", "job_id", "parent_run_id", "parent_text_input_hash",
                "archive_manifest_relpath", "archive_manifest_sha256", "review_policy_sha256"}
    if (not isinstance(request, dict) or set(request) != required or
            request.get("schema_version") != "live.audio_review.request.experimental.v1" or
            any(not isinstance(request.get(key), str) or not request[key] for key in required) or
            any(not HEX64.fullmatch(request[key]) for key in
                ("parent_text_input_hash", "archive_manifest_sha256", "review_policy_sha256")) or
            not isinstance(clock_tolerance_samples, int) or clock_tolerance_samples < 0):
        raise ValueError("Invalid audio review request")
    job_id, run_id = request["job_id"], request["parent_run_id"]
    if not re.fullmatch(r"[0-9a-f-]{36}", job_id) or not re.fullmatch(r"[0-9a-f-]{36}", run_id):
        raise ValueError("Invalid job or run identity")
    parent_path = managed_path(managed_root, f"runs/{job_id}/{run_id}/run_manifest.json")
    parent = json.loads(parent_path.read_text(encoding="utf-8"))
    if (parent.get("job_id") != job_id or parent.get("run_id") != run_id or
            parent.get("text_input_hash") != request["parent_text_input_hash"] or
            parent.get("status") not in ("completed", "completed_with_warnings")):
        raise ValueError("Parent result identity or state mismatch")
    transcript_path = managed_path(managed_root, f"runs/{job_id}/{run_id}/transcript.json")
    if digest(transcript_path) != parent.get("artifact_hashes", {}).get("transcript.json"):
        raise ValueError("Parent transcript hash mismatch")
    transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
    if transcript.get("text_input_hash") != request["parent_text_input_hash"]:
        raise ValueError("Parent transcript text identity mismatch")
    archive_path = managed_path(managed_root, request["archive_manifest_relpath"])
    if digest(archive_path) != request["archive_manifest_sha256"]:
        raise ValueError("Archive manifest hash mismatch")
    archive = json.loads(archive_path.read_text(encoding="utf-8"))
    if (archive.get("schema_version") != "audio_archive.v1" or archive.get("job_id") != job_id or
            archive.get("audio_policy") != "archived" or archive.get("complete") is not True or
            archive.get("sample_rate") != 48000 or archive.get("channels") != 1 or
            archive.get("sample_format") != "s16le"):
        raise ValueError("Archive is incomplete or incompatible")
    wav_path = managed_path(managed_root, archive.get("wav_relpath"))
    if wav_path.stat().st_size != archive.get("wav_size_bytes") or digest(wav_path) != archive.get("wav_sha256"):
        raise ValueError("Archived WAV size or hash mismatch")
    with wave.open(str(wav_path), "rb") as wav:
        if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth(), wav.getcomptype()) != (
                1, 48000, 2, "NONE"):
            raise ValueError("Archived WAV format mismatch")
        wav_frames = wav.getnframes()
    sessions = archive.get("sessions")
    frozen = transcript.get("capture_sessions")
    if (not isinstance(sessions, list) or not isinstance(frozen, list) or
            len(sessions) != len(frozen) or not sessions):
        raise ValueError("Archive session count mismatch")
    mapping = {}
    expected_start = 0
    for index, (session, capture) in enumerate(zip(sessions, frozen), 1):
        if (session.get("capture_index") != index or capture.get("capture_index") != index or
                session.get("session_id") != capture.get("session_id") or
                session["session_id"] in mapping or
                session.get("output_sample_start") != expected_start or
                type(session.get("output_sample_end")) is not int or
                session["output_sample_end"] <= expected_start):
            raise ValueError("Archive session order or span mismatch")
        rate, count = session.get("source_sample_rate"), session.get("source_samples")
        if (type(rate) is not int or not 8000 <= rate <= 96000 or
                type(count) is not int or count <= 0):
            raise ValueError("Archive source clock invalid")
        output_samples = session["output_sample_end"] - expected_start
        expected_output = count * 48000 / rate
        if abs(output_samples - expected_output) > clock_tolerance_samples:
            raise ValueError("Archive source/output clock drift exceeds tolerance")
        if session.get("gap_ranges") != []:
            raise ValueError("Audio gaps need a separate reviewed mapping policy")
        mapping[session["session_id"]] = {"wav_start": expected_start,
                                         "wav_end": session["output_sample_end"],
                                         "canonical_end_estimate": ceil(count * 16000 / rate)}
        expected_start = session["output_sample_end"]
    if expected_start != wav_frames:
        raise ValueError("Archive sessions do not cover the WAV")
    spans = []
    for segment in transcript.get("segments", []):
        session = mapping.get(segment.get("session_id"))
        a, b = segment.get("canonical_sample_start"), segment.get("canonical_sample_end")
        if (session is None or type(a) is not int or type(b) is not int or
                not 0 <= a < b <= session["canonical_end_estimate"] + clock_tolerance_samples):
            raise ValueError("Confirmed segment falls outside archived session clock")
        wav_start = session["wav_start"] + floor(a * 3)
        wav_end = session["wav_start"] + ceil(b * 3)
        if wav_end > session["wav_end"] + clock_tolerance_samples:
            raise ValueError("Mapped WAV span exceeds session")
        spans.append({"session_id": segment["session_id"], "segment_id": segment["id"],
                      "canonical_sample_start": a, "canonical_sample_end": b,
                      "wav_sample_start": wav_start,
                      "wav_sample_end": min(wav_end, session["wav_end"])})
    review_id = sha256(json.dumps({"text": request["parent_text_input_hash"],
                                   "archive": request["archive_manifest_sha256"],
                                   "policy": request["review_policy_sha256"]},
                                  sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"schema_version": "live.audio_review.mapping.experimental.v1",
            "review_id": review_id, "parent_run_id": run_id,
            "archive_sha256": request["archive_manifest_sha256"],
            "wav_sha256": archive["wav_sha256"], "session_count": len(mapping),
            "mapped_segments": spans, "review_status": "mapping_only_no_acoustic_candidate"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request-file", type=Path, required=True)
    parser.add_argument("--managed-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists")
    request = json.loads(args.request_file.read_text(encoding="utf-8"))
    report = inspect_archive_handoff(request, args.managed_root.absolute())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "review_status": report["review_status"],
                      "mapped_segments": len(report["mapped_segments"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
