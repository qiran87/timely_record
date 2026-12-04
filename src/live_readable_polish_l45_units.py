"""Lossless, source-bound sentence units for L45 contextual rewriting."""

from __future__ import annotations


def _spans(text: str, *, max_chars: int = 100) -> list[tuple[int, int]]:
    boundaries = []
    start = 0
    for index, char in enumerate(text):
        if char not in "。！？" or index + 1 == len(text):
            continue
        prior = max(text.rfind(mark, start, index) for mark in "，、；：。！？")
        tail = text[prior + 1:index].strip()
        # A tiny phrase before a full stop is often an ASR cut, so keep the
        # following clause in the same editable unit.
        if len(tail) <= 5:
            continue
        if index + 1 - start >= 6:
            boundaries.append(index + 1)
            start = index + 1
    boundaries.append(len(text))
    output = []
    start = 0
    for end in boundaries:
        while end - start > max_chars:
            choices = [i + 1 for i in range(start + 30, min(end, start + max_chars))
                       if text[i] in "，、；："]
            cut = choices[-1] if choices else start + max_chars
            output.append((start, cut))
            start = cut
        if end > start:
            output.append((start, end))
            start = end
    return output


def _slice_parts(row: dict, start: int, end: int) -> list[dict]:
    parts = []
    cursor = 0
    for part in row["parts"]:
        following = cursor + len(part["text"])
        a, b = max(start, cursor), min(end, following)
        if a < b:
            parts.append({**part, "text": part["text"][a - cursor:b - cursor]})
        cursor = following
    if "".join(part["text"] for part in parts) != row["text"][start:end]:
        raise ValueError("source parts do not cover sentence unit")
    return parts


def split_rows(rows: list[dict]) -> list[dict]:
    units = []
    for row in rows:
        for index, (start, end) in enumerate(_spans(row["text"])):
            units.append({**row, "turn_id": f"{row['turn_id']}:u{index:02d}",
                          "source_turn_id": row["turn_id"],
                          "source_start": start, "source_end": end,
                          "text": row["text"][start:end],
                          "parts": _slice_parts(row, start, end)})
    return units


def assemble_rows(rows: list[dict], units: list[dict], revisions: list[dict]) -> list[dict]:
    by_unit = {item["turn_id"]: item["candidate_text"] for item in revisions}
    by_row = {row["turn_id"]: [] for row in rows}
    for unit in units:
        by_row[unit["source_turn_id"]].append((unit["source_start"], unit["source_end"],
                                               by_unit.get(unit["turn_id"], unit["text"])))
    result = []
    for row in rows:
        spans = sorted(by_row[row["turn_id"]])
        cursor = 0
        for start, end, _ in spans:
            if start != cursor:
                raise ValueError("sentence units have a gap or overlap")
            cursor = end
        if cursor != len(row["text"]):
            raise ValueError("sentence units do not cover row")
        result.append({**row, "text": "".join(text for _, _, text in spans)})
    return result
