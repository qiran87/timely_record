"""Versioned L37 rule projection for the default live reader transcript."""

from __future__ import annotations

from live_readable_l37 import project, render, turns

SCHEMA_VERSION = "readable_turns.v1"
POLICY_VERSION = "l41_l37_rules_baseline_v1"


def build_readable_turns_v1(transcript: dict, readable_blocks: list[dict]) -> dict:
    """Validate every v3 span, then make a source preserving reader projection.

    A text-only assignment never changes transcript speaker_spans. Its part
    remains pending review even though the readable row shows a speaker ID.
    """
    if transcript.get("schema_version") not in ("2.1", "3.1"):
        raise ValueError("L41 requires a v3 speaker-span transcript")
    segments = transcript.get("segments")
    if not isinstance(segments, list) or not isinstance(readable_blocks, list):
        raise ValueError("L41 source arrays missing")
    prepared = []
    cursor = 0
    source_text = []
    for segment in segments:
        encoded = segment["text"].encode("utf-8")
        spans = segment.get("speaker_spans")
        if not isinstance(spans, list) or not spans:
            raise ValueError("L41 source span missing")
        byte_cursor = 0
        source_text.append(segment["text"])
        for index, span in enumerate(spans):
            if cursor >= len(readable_blocks):
                raise ValueError("L41 source block missing")
            block = readable_blocks[cursor]
            start, end = span["char_byte_start"], span["char_byte_end"]
            if not (type(start) is int and type(end) is int and start == byte_cursor
                    and end > start and end <= len(encoded)):
                raise ValueError("L41 source bytes not contiguous")
            try:
                text = encoded[start:end].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("L41 source bytes split a character") from exc
            ref = {"session_id": segment["session_id"],
                   "segment_id": segment["id"], "span_index": index}
            if (block.get("block_id") != f"block_{cursor + 1:04d}"
                    or block.get("source_refs") != [ref]
                    or block.get("capture_index") != segment["capture_index"]
                    or block.get("start_ms") != span["canonical_sample_start"] // 16
                    or block.get("end_ms") != (span["canonical_sample_end"] + 15) // 16
                    or block.get("speaker_status") != span["speaker_status"]
                    or block.get("speaker_ids") != span["speaker_ids"]
                    or block.get("text") != text):
                raise ValueError("L41 source block differs from transcript")
            prepared.append({**block, "_source_byte_start": start,
                             "_source_byte_end": end,
                             "_source_flags": segment.get("flags", []),
                             "_time_evidence": span.get("time_evidence")})
            cursor += 1
            byte_cursor = end
        if byte_cursor != len(encoded):
            raise ValueError("L41 source bytes omit text")
    if cursor != len(readable_blocks) or "".join(b["text"] for b in prepared) != "".join(source_text):
        raise ValueError("L41 source blocks do not cover transcript")
    parts, _ = project(prepared)
    rows = turns(parts)
    if len(parts) != len(readable_blocks) or "".join(row["text"] for row in rows) != "".join(source_text):
        raise ValueError("L41 projection changed source text")
    return {"schema_version": SCHEMA_VERSION, "policy_version": POLICY_VERSION,
            "source_readable_schema": "readable_blocks.v3",
            "source_transcript_schema": transcript["schema_version"],
            "source_blocks": len(readable_blocks),
            "source_characters": sum(len(s) for s in source_text),
            "pending_review_parts": sum(part["review_state"] == "pending" for part in parts),
            "turns": rows}


def render_readable_turns_v1(projection: dict) -> str:
    if projection.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Unsupported L41 readable-turn projection")
    return render(projection["turns"])
