"""Bounded archived-audio boundary candidates, never automatic text edits.

Requires an apps-issued managed request. The contract validator checks the
WAV, parent text and session clock before any optional ASR decoding begins.
"""
from __future__ import annotations

import argparse
import audioop
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from live_asr import SenseVoiceFinal  # noqa: E402
from live_audio_review_contract import digest, inspect_archive_handoff, managed_path  # noqa: E402

WINDOW_SAMPLES_48K = 3 * 48000
SELECTION_POLICY_VERSION = "boundary_round_robin_v2"


def choose_boundary_windows(mapping: dict, transcript: dict, archive: dict,
                            *, max_windows: int = 4,
                            max_extra_seconds_per_minute: int = 12) -> list[dict]:
    if not 0 <= max_windows <= 32 or not 0 <= max_extra_seconds_per_minute <= 12:
        raise ValueError("Invalid archived review budget")
    if max_windows == 0 or max_extra_seconds_per_minute == 0:
        return []
    by_id = {(item["session_id"], item["id"]): item for item in transcript["segments"]}
    session_spans = {item["session_id"]: (item["output_sample_start"], item["output_sample_end"],
                                          item["capture_index"])
                     for item in archive["sessions"]}
    spans = mapping["mapped_segments"]
    proposed = []
    for left, right in zip(spans, spans[1:]):
        if left["session_id"] != right["session_id"]:
            continue
        gap = right["wav_sample_start"] - left["wav_sample_end"]
        if abs(gap) > 48000:  # Long silence or large overlap is not a boundary bridge.
            continue
        boundary = (left["wav_sample_end"] + right["wav_sample_start"]) // 2
        session_start, session_end, capture_index = session_spans[left["session_id"]]
        start = max(session_start, boundary - WINDOW_SAMPLES_48K // 2)
        end = min(session_end, start + WINDOW_SAMPLES_48K)
        if end - start < 48000:
            continue
        left_raw = by_id[(left["session_id"], left["segment_id"])]
        right_raw = by_id[(right["session_id"], right["segment_id"])]
        risky = any(item.get("speaker_status") != "assigned" or item.get("flags")
                    for item in (left_raw, right_raw))
        proposed.append({"session_id": left["session_id"],
                         "capture_index": capture_index,
                         "left_segment_id": left["segment_id"],
                         "right_segment_id": right["segment_id"],
                         "wav_sample_start": start, "wav_sample_end": end,
                         "canonical_boundary_sample": left["canonical_sample_end"],
                         "risk_priority": 1 if risky else 0})
    # Acoustic risk first, then capture order; budget is charged by requested
    # audio length, even when candidate windows overlap.
    proposed.sort(key=lambda x: (-x["risk_priority"], x["capture_index"], x["canonical_boundary_sample"]))
    buckets = {}
    for item in proposed:
        bucket = (item["capture_index"], item["canonical_boundary_sample"] // (60 * 16000))
        buckets.setdefault(bucket, []).append(item)
    selected = []
    # Round-robin over capture-minute buckets so a long meeting is not spent
    # entirely on its first minute when the total window cap is small.
    while len(selected) < max_windows and any(buckets.values()):
        progressed = False
        for bucket in sorted(buckets):
            while buckets[bucket]:
                item = buckets[bucket].pop(0)
                seconds = (item["wav_sample_end"] - item["wav_sample_start"]) / 48000
                nearby = sum((other["wav_sample_end"] - other["wav_sample_start"]) / 48000
                             for other in selected
                             if other["session_id"] == item["session_id"] and
                             abs(other["canonical_boundary_sample"] - item["canonical_boundary_sample"])
                             < 60 * 16000)
                if nearby + seconds > max_extra_seconds_per_minute:
                    continue
                selected.append(item)
                progressed = True
                break
            if len(selected) == max_windows:
                break
        if not progressed:
            break
    return selected


def read_window(wav: wave.Wave_read, start: int, end: int) -> np.ndarray:
    if not 0 <= start < end <= wav.getnframes() or end - start > 8 * 48000:
        raise ValueError("Invalid bounded WAV window")
    wav.setpos(start)
    pcm = wav.readframes(end - start)
    converted, _ = audioop.ratecv(pcm, 2, 1, 48000, 16000, None)
    return np.frombuffer(converted, dtype='<i2').astype(np.float32) / 32768


def execute(request: dict, managed_root: Path, model: Path, tokens: Path,
            output: Path, *, max_windows: int = 4) -> dict:
    mapping = inspect_archive_handoff(request, managed_root)
    job, run = request["job_id"], request["parent_run_id"]
    transcript_path = managed_path(managed_root, f"runs/{job}/{run}/transcript.json")
    transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
    archive_path = managed_path(managed_root, request["archive_manifest_relpath"])
    archive = json.loads(archive_path.read_text(encoding="utf-8"))
    wav_path = managed_path(managed_root, archive["wav_relpath"])
    if not model.is_file() or not tokens.is_file():
        raise FileNotFoundError("SenseVoice model assets are missing")
    model_hash, tokens_hash = digest(model), digest(tokens)
    windows = choose_boundary_windows(mapping, transcript, archive, max_windows=max_windows)
    review_id = sha256(json.dumps({"mapping_id": mapping["review_id"],
                                   "model_sha256": model_hash, "tokens_sha256": tokens_hash,
                                   "selection_policy_version": SELECTION_POLICY_VERSION,
                                   "windows": [(item["session_id"], item["wav_sample_start"],
                                                item["wav_sample_end"]) for item in windows]},
                                  sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if output.exists():
        previous = json.loads(output.read_text(encoding="utf-8"))
        if (previous.get("schema_version") != "live.audio_review.candidates.experimental.v1" or
                previous.get("review_id") != review_id or
                previous.get("archive_manifest_sha256") != request["archive_manifest_sha256"] or
                previous.get("parent_text_input_hash") != request["parent_text_input_hash"] or
                previous.get("status") not in ("completed", "skipped") or
                previous.get("candidate_count") != len(previous.get("candidates", []))):
            raise ValueError("Existing audio review output has a different identity or is incomplete")
        return previous
    candidates = []
    if windows:
        with wave.open(str(wav_path), "rb") as wav, SenseVoiceFinal(model, tokens, 2) as decoder:
            for item in windows:
                signal = read_window(wav, item["wav_sample_start"], item["wav_sample_end"])
                candidate = decoder.decode(signal)
                candidates.append({**item, "candidate_text": candidate,
                                   "candidate_status": "proposed_not_verified"})
    if (digest(model) != model_hash or digest(tokens) != tokens_hash or
            digest(wav_path) != archive["wav_sha256"] or
            digest(transcript_path) != json.loads(managed_path(
                managed_root, f"runs/{job}/{run}/run_manifest.json").read_text(encoding="utf-8"))
                ["artifact_hashes"]["transcript.json"]):
        raise ValueError("Review assets changed during decoding")
    result = {"schema_version": "live.audio_review.candidates.experimental.v1",
              "review_id": review_id, "parent_run_id": run,
              "parent_text_input_hash": request["parent_text_input_hash"],
              "archive_manifest_sha256": request["archive_manifest_sha256"],
              "model_sha256": model_hash, "tokens_sha256": tokens_hash,
              "selection_policy_version": SELECTION_POLICY_VERSION,
              "status": "completed" if candidates else "skipped", "candidate_count": len(candidates),
              "candidates": candidates, "automatic_text_edits": 0,
              "semantic_accuracy_status": "not_evaluated"}
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                     prefix=".audio-review-", suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.link(temporary, output)  # Exclusive publication; never replace a peer's review.
    finally:
        temporary.unlink(missing_ok=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request-file", type=Path, required=True)
    parser.add_argument("--managed-root", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--tokens", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-windows", type=int, default=4)
    args = parser.parse_args()
    result = execute(json.loads(args.request_file.read_text(encoding="utf-8")),
                     args.managed_root.absolute(), args.model, args.tokens, args.output,
                     max_windows=args.max_windows)
    print(json.dumps({"output": str(args.output), "candidate_count": result["candidate_count"],
                      "status": result["status"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
