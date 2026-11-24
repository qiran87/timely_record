"""L37 shadow projection from an already finalized live run.

The projection is deliberately separate from the authoritative v3 result.
Text-only speaker choices are marked provisional and must not be published as
verified speaker attribution.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

from live_readable_semantic_choice import choose_relations

POLICY = "l37_shadow_v1"
REPLIES = {"对", "是的", "嗯", "不是", "可以", "好", "对的", "没错"}
PUNCT = "，。！？,.!?；;：:、 \t\n"
SPEAKER = re.compile(r"^speaker_[1-9][0-9]*$")


class NoPreviewSpeaker(ValueError):
    """No source speaker ID can support a readable trial attribution."""


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _source(run: Path) -> tuple[dict, list[dict], dict]:
    manifest = json.loads((run / "run_manifest.json").read_text(encoding="utf-8"))
    output_dir = Path(manifest["output_dir"])
    for name, expected in {**manifest["output_hashes"], **manifest["artifact_hashes"]}.items():
        location = output_dir / name if name in manifest["output_hashes"] else run / name
        if _hash(location) != expected:
            raise ValueError(f"source hash mismatch: {name}")
    source = json.loads((run / "transcript.json").read_text(encoding="utf-8"))
    readable = json.loads((run / "readable_blocks.v3.json").read_text(encoding="utf-8"))
    if readable["schema_version"] != "readable_blocks.v3" or source["schema_version"] != "2.1":
        raise ValueError("unsupported source schema")
    segments = {(s["session_id"], s["id"]): s for s in source["segments"]}
    blocks = readable["blocks"]
    seen = set()
    seen_order = []
    for block in blocks:
        refs = block["source_refs"]
        if len(refs) != 1:
            raise ValueError("one source span required per v3 block")
        ref = refs[0]
        key = (ref["session_id"], ref["segment_id"], ref["span_index"])
        if key in seen:
            raise ValueError("duplicate source span")
        seen.add(key)
        seen_order.append(key)
        seg = segments[(key[0], key[1])]
        span = seg["speaker_spans"][key[2]]
        start, end = span["char_byte_start"], span["char_byte_end"]
        raw = seg["text"].encode("utf-8")[start:end].decode("utf-8")
        if (raw != block["text"] or span["speaker_status"] != block["speaker_status"]
                or span["speaker_ids"] != block["speaker_ids"]
                or seg["capture_index"] != block["capture_index"]):
            raise ValueError("source span mismatch")
        block["_source_byte_start"] = start
        block["_source_byte_end"] = end
        block["_source_flags"] = seg.get("flags", [])
        block["_time_evidence"] = span.get("time_evidence")
    expected_order = [(s["session_id"], s["id"], i)
                      for s in source["segments"] for i in range(len(s["speaker_spans"]))]
    if seen_order != expected_order:
        raise ValueError("source span coverage mismatch")
    return manifest, blocks, segments


def _anchor(blocks: list[dict], index: int, direction: int) -> tuple[int, dict] | None:
    origin = blocks[index]
    cursor = index + direction
    while 0 <= cursor < len(blocks):
        block = blocks[cursor]
        if block["capture_index"] != origin["capture_index"]:
            return None
        gap = (origin["start_ms"] - block["end_ms"] if direction < 0
               else block["start_ms"] - origin["end_ms"])
        if gap > 1500:
            return None
        if block["speaker_status"] == "assigned" and len(block["speaker_ids"]) == 1:
            return cursor, block
        cursor += direction
    return None


def _protected(text: str) -> bool:
    return text.strip(PUNCT) in REPLIES


def _item(blocks: list[dict], index: int) -> dict:
    b = blocks[index]
    left, right = _anchor(blocks, index, -1), _anchor(blocks, index, 1)
    return {"id": str(index), "left_text": left[1]["text"][-20:] if left else "",
            "target_text": b["text"], "right_text": right[1]["text"][:20] if right else "",
            "left_speaker_id": left[1]["speaker_ids"][0] if left else None,
            "right_speaker_id": right[1]["speaker_ids"][0] if right else None,
            "left_gap_ms": max(0, b["start_ms"] - left[1]["end_ms"]) if left else None,
            "right_gap_ms": max(0, right[1]["start_ms"] - b["end_ms"]) if right else None,
            "source_status": b["speaker_status"],
            "acoustic_competitor": len(b["speaker_ids"]) > 1}


def project(blocks: list[dict], *, runner: Path | None = None,
            model: Path | None = None, max_batches: int = 8) -> tuple[list[dict], dict]:
    """Assign only narrow rule cases; all other displayed IDs remain provisional."""
    if bool(runner) != bool(model):
        raise ValueError("runner and model must be supplied together")
    parts = []
    pending = []
    for i, block in enumerate(blocks):
        status = block["speaker_status"]
        left, right = _anchor(blocks, i, -1), _anchor(blocks, i, 1)
        protected = _protected(block["text"])
        speaker = block["speaker_ids"][0] if status == "assigned" and len(block["speaker_ids"]) == 1 else None
        basis = "source_assigned" if speaker else "abstained"
        if (not speaker and status == "unknown" and not protected
                and len(block["text"]) <= 2 and block["end_ms"] - block["start_ms"] <= 500
                and left and right and left[1]["speaker_ids"] == right[1]["speaker_ids"]
                and "speaker_change_before_text_split" not in block.get("_source_flags", [])
                and left[1]["text"][-1:] not in "。！？.!?"
                and block["start_ms"] >= left[1]["end_ms"]
                and right[1]["start_ms"] >= block["end_ms"]):
            speaker = left[1]["speaker_ids"][0]
            basis = "narrow_same_speaker_rule"
        eligible = (not speaker and not protected and len(block["text"]) <= 12
                    and block["end_ms"] - block["start_ms"] <= 2000
                    and len(block["speaker_ids"]) < 2 and (left or right))
        if eligible:
            pending.append(i)
        parts.append({"block_id": block["block_id"], "source_ref": block["source_refs"][0],
                      "source_byte_start": block.get("_source_byte_start"),
                      "source_byte_end": block.get("_source_byte_end"),
                      "source_time_evidence": block.get("_time_evidence"),
                      "source_flags": block.get("_source_flags", []),
                      "capture_index": block["capture_index"], "start_ms": block["start_ms"],
                      "end_ms": block["end_ms"], "source_status": status,
                      "source_speaker_ids": block["speaker_ids"], "text": block["text"],
                      "speaker_id": speaker, "assignment_basis": basis,
                      "semantic_relation_candidate": None, "protected_reply": protected,
                      "review_state": "verified_source" if basis == "source_assigned" else "pending"})
    batches = 0
    model_seconds = 0.0
    failures = 0
    prompt_hashes = []
    if runner:
        for offset in range(0, min(len(pending), max_batches * 8), 8):
            indices = pending[offset:offset + 8]
            try:
                result = choose_relations([_item(blocks, i) for i in indices],
                                          runner=runner, model=model)
                model_seconds += result["wall_seconds"]
                prompt_hashes.append(result.get("prompt_sha256"))
                batches += 1
                for i in indices:
                    parts[i]["semantic_relation_candidate"] = result["choices"][str(i)]
            except (ValueError, RuntimeError, subprocess.TimeoutExpired, OSError):
                failures += 1
                batches += 1
    for i, part in enumerate(parts):
        if part["speaker_id"]:
            continue
        block = blocks[i]
        left, right = _anchor(blocks, i, -1), _anchor(blocks, i, 1)
        relation = part["semantic_relation_candidate"]
        chosen = None
        if relation == "JOIN_LEFT" and left:
            chosen = left[1]["speaker_ids"][0]
        elif relation == "JOIN_RIGHT" and right:
            chosen = right[1]["speaker_ids"][0]
        if chosen and block["speaker_status"] == "unknown" and len(block["speaker_ids"]) < 2:
            part["speaker_id"] = chosen
            part["assignment_basis"] = "semantic_text_only_provisional"
        else:
            # A read-only preview needs a visible ID, but this fallback cannot
            # turn an unknown/overlap source into a verified attribution.
            candidates = [a[1]["speaker_ids"][0] for a in (left, right) if a]
            if len(block["speaker_ids"]) == 1:
                chosen = block["speaker_ids"][0]
            elif candidates:
                chosen = candidates[0]
            elif block["speaker_ids"]:
                chosen = block["speaker_ids"][0]
            if not chosen:
                raise NoPreviewSpeaker(f"no preview speaker available: {block['block_id']}")
            part["speaker_id"] = chosen
            part["assignment_basis"] = "fallback_text_only_provisional"
        if not SPEAKER.fullmatch(part["speaker_id"]):
            raise ValueError("invalid preview speaker")
    return parts, {"semantic_eligible": len(pending), "semantic_batches": batches,
                   "semantic_wall_seconds": round(model_seconds, 3),
                   "semantic_failures": failures, "semantic_unattempted": max(0, len(pending) - batches * 8),
                   "semantic_prompt_sha256": prompt_hashes}


def turns(parts: list[dict]) -> list[dict]:
    rows = []
    for part in parts:
        attach = (rows and rows[-1]["speaker_id"] == part["speaker_id"]
                  and rows[-1]["capture_index"] == part["capture_index"]
                  and not rows[-1]["parts"][-1]["protected_reply"] and not part["protected_reply"]
                  and rows[-1]["parts"][-1]["semantic_relation_candidate"] != "INDEPENDENT"
                  and part["semantic_relation_candidate"] != "INDEPENDENT"
                  and 0 <= part["start_ms"] - rows[-1]["end_ms"] <= 1500
                  and part["end_ms"] - rows[-1]["start_ms"] <= 30000
                  and len(rows[-1]["text"]) + len(part["text"]) <= 300)
        if attach:
            rows[-1]["end_ms"] = part["end_ms"]
            rows[-1]["text"] += part["text"]
            rows[-1]["parts"].append(part)
        else:
            rows.append({"turn_id": f"turn_{len(rows)+1:04d}",
                         "capture_index": part["capture_index"],
                         "start_ms": part["start_ms"], "end_ms": part["end_ms"],
                         "speaker_id": part["speaker_id"], "text": part["text"],
                         "parts": [part]})
    if "".join(row["text"] for row in rows) != "".join(part["text"] for part in parts):
        raise ValueError("projection lost source text")
    return rows


def _stamp(ms: int) -> str:
    return f"{ms//60000:02d}:{ms//1000%60:02d}.{ms%1000:03d}"


def render(rows: list[dict]) -> str:
    multiple_captures = len({row["capture_index"] for row in rows}) > 1
    return "# 会议对话稿\n\n" + "\n".join(
        f"[{'第' + str(row['capture_index']) + '段 ' if multiple_captures else ''}"
        f"{_stamp(row['start_ms'])}–{_stamp(row['end_ms'])}] "
        f"{row['speaker_id']}：{row['text']}"
        for row in rows) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--runner", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--max-batches", type=int, default=8)
    args = parser.parse_args()
    if args.output_dir.exists() or args.max_batches < 0:
        parser.error("output directory must be new and max-batches nonnegative")
    started = time.monotonic()
    manifest, blocks, _ = _source(args.source_run)
    parts, metrics = project(blocks, runner=args.runner, model=args.model,
                             max_batches=args.max_batches)
    rows = turns(parts)
    args.output_dir.mkdir(parents=True)
    shutil.copyfile(Path(manifest["output_dir"]) / "meeting_transcript.md",
                    args.output_dir / "meeting_transcript.md")
    (args.output_dir / "meeting_readable_transcript.md").write_text(render(rows), encoding="utf-8")
    audit = {"schema_version": "readable_turns.shadow.v1", "policy_version": POLICY,
             "status": "text_only_preview_not_publishable",
             "source_run_id": manifest["run_id"], "source_manifest_sha256": _hash(args.source_run / "run_manifest.json"),
             "semantic_model_sha256": _hash(args.model) if args.model else None,
             "semantic_runner_sha256": _hash(args.runner) if args.runner else None,
             "source_blocks": len(blocks), "source_characters": sum(len(b["text"]) for b in blocks),
             "rows": len(rows), "pending_review": sum(p["review_state"] == "pending" for p in parts),
             "rule_assigned": sum(p["assignment_basis"] == "narrow_same_speaker_rule" for p in parts),
             "semantic_provisional": sum(p["assignment_basis"] == "semantic_text_only_provisional" for p in parts),
             "fallback_provisional": sum(p["assignment_basis"] == "fallback_text_only_provisional" for p in parts),
             "protected_replies": sum(p["protected_reply"] for p in parts),
             "wall_seconds": round(time.monotonic() - started, 3), **metrics,
             "turns": rows}
    (args.output_dir / "readable_turns.shadow.v1.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in audit.items() if k != "turns"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
