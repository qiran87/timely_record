"""Lossless, deterministic reading groups for a speaker-attributed transcript."""
from __future__ import annotations


def build_turns(
    segments: list[dict],
    max_gap_ms: int = 1500,
    max_span_ms: int = 30000,
    max_chars: int = 300,
) -> list[dict]:
    """Group only adjacent, non-overlapping spans of one certain speaker.

    Each source segment remains in exactly one turn. Overlap and unknown spans
    remain independent because their text cannot safely be assigned to a person.
    """
    turns: list[dict] = []
    for segment in segments:
        previous = turns[-1] if turns else None
        can_merge = (
            previous is not None
            and previous["speaker_status"] == "assigned"
            and segment["speaker_status"] == "assigned"
            and previous["speaker_ids"] == segment["speaker_ids"]
            and 0 <= segment["start_ms"] - previous["end_ms"] <= max_gap_ms
            and segment["end_ms"] - previous["start_ms"] <= max_span_ms
            and sum(len(source["text"]) for source in previous["sources"]) + len(segment["text"]) <= max_chars
        )
        if can_merge:
            previous["end_ms"] = segment["end_ms"]
            previous["sources"].append(segment)
        else:
            turns.append({
                "start_ms": segment["start_ms"],
                "end_ms": segment["end_ms"],
                "speaker_ids": segment["speaker_ids"],
                "speaker_status": segment["speaker_status"],
                "sources": [segment],
            })
    return turns


def display_text(sources: list[dict]) -> str:
    """Join source text for display, adding only needed ASCII word spacing."""
    result = ""
    for source in sources:
        part = source["text"]
        if result and part and not result[-1].isspace() and not part[0].isspace():
            if result[-1].isascii() and (result[-1].isalnum() or result[-1] in ",.!?:;") and part[0].isascii() and part[0].isalnum():
                result += " "
        result += part
    return result


def to_readable_blocks(turns: list[dict]) -> list[dict]:
    """Project the exact Markdown grouping into a bounded UI data contract."""
    return [{
        "block_id": f"block_{index:04d}",
        "start_ms": turn["start_ms"],
        "end_ms": turn["end_ms"],
        "speaker_status": turn["speaker_status"],
        "speaker_ids": list(turn["speaker_ids"]),
        "source_seg_ids": [source["id"] for source in turn["sources"]],
        "text": display_text(turn["sources"]),
        "flags": sorted({flag for source in turn["sources"] for flag in source["flags"]}),
    } for index, turn in enumerate(turns, start=1)]
