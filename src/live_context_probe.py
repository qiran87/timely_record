"""Replay right-context SenseVoice observations against one B2 transcript.

This experimental command keeps the confirmed product journal unchanged. It
creates three independently inspectable transcript projections, one for each
maximum amount of right-side audio available when a recent cut is reviewed.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

try:
    from .live_context_review import apply_revision, propose_revision
except ImportError:
    from live_context_review import apply_revision, propose_revision


def project(transcript: dict, rows: list[dict], right_seconds: int) -> tuple[dict, dict]:
    if right_seconds not in (1, 2, 3):
        raise ValueError("Right context must be one, two or three seconds")
    output = deepcopy(transcript)
    segments = output["segments"]
    accepted = []
    windows = 0
    for row in rows:
        seam = row["seam_ms"] * 16
        pair = next(((a, b) for a, b in zip(segments, segments[1:])
                     if a["canonical_sample_end"] == seam and
                     b["canonical_sample_start"] == seam and
                     a["session_id"] == b["session_id"]), None)
        if pair is None:
            continue
        windows += sum(str(second) in row["windows"] for second in range(1, right_seconds + 1))
        # A candidate needs agreement between consecutive observations, so a
        # single one-second window is diagnostic only. Later observations do
        # not erase an accepted earlier correction at the same cut.
        for second in range(2, right_seconds + 1):
            before, current = row["windows"].get(str(second - 1)), row["windows"].get(str(second))
            if before is None or current is None:
                continue
            proposal = propose_revision(pair[0], pair[1], before["text"], current["text"])
            if proposal is None:
                continue
            revised = apply_revision(segments, proposal)
            if revised is None:
                continue
            segments = revised
            output["segments"] = segments
            accepted.append({"cut_ms": row["seam_ms"], "confirmed_at_seconds": second,
                             "old_fragment": proposal["old_fragment"],
                             "heard_fragment": proposal["heard_fragment"],
                             "segment_ids": proposal["segment_ids"]})
            break
    return output, {"right_seconds": right_seconds, "windows_available": windows,
                    "accepted": accepted, "accepted_count": len(accepted),
                    "window_decode_ms": sum(window["decode_ms"] for row in rows
                      for second, window in row["windows"].items() if int(second) <= right_seconds)}


def main() -> None:
    from live_finalize import render_live_documents
    parser = argparse.ArgumentParser()
    parser.add_argument("--transcript-json", type=Path, required=True)
    parser.add_argument("--window-json", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    if args.output_root.exists():
        parser.error("Output root already exists")
    transcript = json.loads(args.transcript_json.read_text(encoding="utf-8"))
    windows = json.loads(args.window_json.read_text(encoding="utf-8"))
    if (transcript.get("source_kind") != "live_microphone" or
            windows.get("schema_version") != "context_window_probe.v1" or
            windows.get("source_transcript_sha256") !=
            sha256(args.transcript_json.read_bytes()).hexdigest()):
        parser.error("Input contracts are incompatible")
    args.output_root.mkdir(parents=True)
    for second in (1, 2, 3):
        revised, metrics = project(transcript, windows["rows"], second)
        folder = args.output_root / f"right_{second}s"
        folder.mkdir()
        document = render_live_documents(revised, [], {})["meeting_transcript.md"]
        (folder / "meeting_transcript.md").write_text(document, encoding="utf-8")
        (folder / "transcript.experimental.json").write_text(
            json.dumps(revised, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (folder / "review_metrics.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"output": str(folder / "meeting_transcript.md"), **metrics},
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
