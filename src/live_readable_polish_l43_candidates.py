"""Generic source-anchored punctuation and repeated-term choices for L43."""

from __future__ import annotations

from collections import Counter
import re

from live_readable_polish_l43 import compile_phase


def _unique_anchor(text: str, start: int, end: int, replacement: str) -> tuple[str, str] | None:
    for flank in (3, 5, 8, 10):
        a, b = max(0, start - flank), min(len(text), end + flank)
        before = text[a:b]
        if len(before) > 24:
            continue
        if text.count(before) == 1:
            return before, text[a:start] + replacement + text[end:b]
    return None


def punctuation_options(rows: list[dict], start: int, end: int) -> list[dict]:
    choices = []
    connectors = ("就", "然后", "但是", "所以", "而且", "也", "哪些", "第二", "很多", "一般")
    separators = "，。！？；：、,.!?;:"
    for row in rows[start:end]:
        text = row["text"]
        if any(p.get("protected_reply") for p in row["parts"]):
            continue
        for at, char in enumerate(text):
            if char != "。" or at == 0 or at + 1 == len(text):
                continue
            if not ('\u4e00' <= text[at - 1] <= '\u9fff'
                    and '\u4e00' <= text[at + 1] <= '\u9fff'):
                continue
            previous = max((text.rfind(mark, 0, at) for mark in separators), default=-1)
            phrase = text[previous + 1:at].strip()
            if not 1 <= len(phrase) <= 12:
                continue
            right = text[at + 1:]
            anchor = _unique_anchor(text, at, at + 1, "，")
            if not anchor:
                continue
            before, after = anchor
            proposal = {"turn_id": row["turn_id"], "before": before, "after": after}
            compiled, rejected = compile_phase({"edits": [proposal]}, rows, start, end, "punct")
            if not compiled or rejected:
                continue
            score = 30 - len(phrase) + (12 if right.startswith(connectors) else 0)
            choices.append({"turn_id": row["turn_id"], "before": before,
                            "after": after, "score": score, "proposal": proposal})
    choices.sort(key=lambda x: (-x["score"], x["turn_id"], x["before"]))
    selected = choices[:12]
    return [{"id": f"p{i:03d}", **item} for i, item in enumerate(selected)]


def _han_grams(text: str, lengths: tuple[int, ...] = (4, 5, 3)) -> list[str]:
    output = []
    for sequence in re.findall(r"[\u4e00-\u9fff]+", text):
        for length in lengths:
            output.extend(sequence[i:i + length]
                          for i in range(len(sequence) - length + 1))
    return output


def context_word_options(rows: list[dict], start: int, end: int) -> list[dict]:
    captures = {row["capture_index"] for row in rows[start:end]}
    if len(captures) != 1:
        return []
    capture = next(iter(captures))
    nearby = [row for row in rows[max(0, start - 5):min(len(rows), end + 5)]
              if row["capture_index"] == capture]
    frequencies = Counter(gram for row in nearby for gram in _han_grams(row["text"]))
    common = [(word, freq) for word, freq in frequencies.items() if freq >= 2]
    choices = []
    seen = set()
    for row in rows[start:end]:
        if any(p.get("protected_reply") for p in row["parts"]):
            continue
        for original in set(_han_grams(row["text"])):
            if row["text"].count(original) != 1:
                continue
            for candidate, frequency in common:
                if (len(candidate) != len(original) or candidate == original
                        or frequency < frequencies[original]
                        or sum(a != b for a, b in zip(candidate, original)) != 1):
                    continue
                key = (row["turn_id"], original, candidate)
                if key in seen:
                    continue
                seen.add(key)
                proposal = {"turn_id": row["turn_id"], "before": original, "after": candidate}
                compiled, rejected = compile_phase({"edits": [proposal]}, rows, start, end, "context_word")
                if not compiled or rejected:
                    continue
                choices.append({"turn_id": row["turn_id"], "before": original,
                                "after": candidate, "score": len(original) * 10 + frequency * 5,
                                "proposal": proposal, "evidence": compiled[0]["evidence"]})
    choices.sort(key=lambda x: (-x["score"], x["turn_id"], x["before"], x["after"]))
    selected = choices[:12]
    return [{"id": f"w{i:03d}", **item} for i, item in enumerate(selected)]
