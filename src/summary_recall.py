"""Bounded, source-grounded detail recall for numbered ASR lists.

The ordinary minutes remain authoritative. A list review may append factual
detail, but an invalid review must never replace or invalidate those minutes.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re


MARKER = re.compile(r"第[一二三四五六七八九十\d]+(?P<kind>类|项|点|阶段|方面)")
SOURCE_ROLE = re.compile(r"(?:也)?是[^第]{0,15}?(?:主要|重要)的?[^第]{1,10}?来源")
UNSEGMENTED_EXAMPLES = re.compile(r"[，,]包括([^，。；]{1,40})[，,](?=主要)")
MAX_ITEMS = 7
TEXT_CHARS = 85


@dataclass(frozen=True)
class NumberedList:
    segments: tuple[dict, ...]
    markers: tuple[str, ...]
    member_ids: tuple[frozenset[str], ...]


def choose_numbered_list(segments: list[dict]) -> NumberedList | None:
    found = [(i, match.group(), match.group("kind"))
             for i, segment in enumerate(segments)
             for match in MARKER.finditer(segment["text"])]
    clusters: list[list[tuple[int, str, str]]] = []
    for value in found:
        if clusters and value[0] - clusters[-1][-1][0] <= 10 and value[2] == clusters[-1][-1][2]:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    eligible = [group for group in clusters if 3 <= len({x[1] for x in group}) <= 6]
    eligible.sort(key=lambda group: (-len({x[1] for x in group}), group[0][0]))
    for group in eligible:
        start = max(0, group[0][0] - 5)
        end = min(len(segments), group[-1][0] + 4)
        if end - start > 30:
            continue
        selected = tuple(segments[start:end])
        joined = "".join(s["text"] for s in selected)
        offsets = []
        cursor = 0
        for segment in selected:
            offsets.append((cursor, cursor + len(segment["text"]), segment["id"]))
            cursor += len(segment["text"])
        positions = list(MARKER.finditer(joined))
        markers = tuple(dict.fromkeys(x[1] for x in group))
        if tuple(dict.fromkeys(match.group() for match in positions)) != markers:
            continue
        member_ids = []
        for i, match in enumerate(positions):
            next_start = positions[i + 1].start() if i + 1 < len(positions) else len(joined)
            member_ids.append(frozenset(sid for left, right, sid in offsets
                                         if left < next_start and right > match.start()))
        return NumberedList(selected, markers, tuple(member_ids))
    return None


def list_grammar(ids: list[str]) -> str:
    id_rule = 'id ::= (' + ' | '.join(f'"\\"{sid}\\""' for sid in ids) + ') ws\n'
    return (
        'root ::= "{" ws "\\"items\\"" ws ":" ws "[" ws '
        f'(item ("," ws item){{0,{MAX_ITEMS - 1}}})? "]" ws "}}" ws\n'
        'item ::= "[" ws string "," ws refs "]" ws\n'
        'refs ::= "[" ws id ("," ws id){0,3} "]" ws\n'
        + id_rule +
        'string ::= "\\\"" ([^"\\\\\\x7F\\x00-\\x1F] | '
        f'"\\\\" (["\\\\bfnrt] | "u" [0-9a-fA-F]{{4}})){{0,{TEXT_CHARS}}} "\\\"" ws\n'
        'ws ::= | " " | "\\n" [ \\t]{0,20}\n'
    )


def list_prompt(candidate: NumberedList) -> str:
    lines = [s["id"] + " " + s["text"] for s in candidate.segments]
    return (
        "Extract the distinct members and stated roles of this source's numbered list. /no_think "
        'Return only compact JSON: {"items":[[text,[segment_ids]],...]}. '
        "The list markers explicitly present in SOURCE are: " + ", ".join(candidate.markers) + ". "
        "Write at most one item per marker, in order. Include a separate final item for a rule "
        "about the whole list only if the source states it. Do not summarize other material. "
        "Each item must retain its marker, member, and distinctive role or consequence; "
        "cite 1–4 most direct IDs containing that member and role. "
        "If wording is cut off or ambiguous, retain only the clear part; do not fill from general knowledge. "
        "Do not combine different members. Do not insert segment IDs into text. "
        f"At most {MAX_ITEMS} items, each text at most {TEXT_CHARS} characters. "
        "No markdown or explanation.\nSOURCE:\n" + "\n".join(lines) + "\nJSON:"
    )


def checked_items(value: dict, candidate: NumberedList) -> list[tuple[str, list[str]]]:
    raw = value.get("items") if isinstance(value, dict) else None
    if not isinstance(raw, list) or not len(candidate.markers) <= len(raw) <= MAX_ITEMS:
        raise ValueError("List review item count invalid")
    allowed = {s["id"] for s in candidate.segments}
    output = []
    for index, item in enumerate(raw):
        if (not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str) or
                not item[0].strip() or len(item[0]) > TEXT_CHARS or
                not isinstance(item[1], list) or not 1 <= len(item[1]) <= 4 or
                any(not isinstance(sid, str) or sid not in allowed for sid in item[1]) or
                re.search(r"seg_\d{4}", item[0])):
            raise ValueError("List review item malformed")
        if index < len(candidate.markers):
            if (candidate.markers[index] not in item[0] or
                    not set(item[1]) <= candidate.member_ids[index]):
                raise ValueError("List review member or evidence misplaced")
        output.append((item[0].strip(), item[1]))
    if len(output) > len(candidate.markers):
        source = "".join(s["text"] for s in candidate.segments)
        if not re.search(r"均|都|全部|所有|各", source):
            raise ValueError("Unstated list-wide rule")
    return output


def parse_list_text(text: str) -> dict:
    decoder = json.JSONDecoder()
    candidates = []
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and "items" in value:
            candidates.append(value)
    if not candidates:
        raise ValueError("List review returned no complete JSON")
    return candidates[-1]


def _next_claim_id(minutes: dict) -> int:
    values = [int(match.group(1)) for section in ("abstract", "topics", "decisions",
              "action_items", "risks", "open_questions") for item in minutes[section]
              if (match := re.fullmatch(r"claim_(\d+)", item["claim_id"]))]
    return max(values, default=0) + 1


def _complete_explicit_roles(candidate: NumberedList, items: list[dict]) -> list[str]:
    source = "".join(s["text"] for s in candidate.segments)
    offsets = []
    cursor = 0
    for segment in candidate.segments:
        offsets.append((cursor, cursor + len(segment["text"]), segment["id"]))
        cursor += len(segment["text"])
    matches = list(MARKER.finditer(source))
    warnings = []
    for index, marker in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(source)
        for found in SOURCE_ROLE.finditer(source[marker.start():end]):
            absolute_start = marker.start() + found.start()
            absolute_end = marker.start() + found.end()
            role_ids = {sid for left, right, sid in offsets if left < absolute_end and right > absolute_start}
            old = items[index]["texts"]["zh"]
            if not role_ids <= set(items[index]["segment_ids"]) or "来源" in old:
                continue
            role = re.sub(r"[。！？]\s*", "", found.group())
            role = re.sub(r"主要的(.+?)的来源", r"主要\1来源", role)
            key = re.search(r"主要(.{1,10}?)来源", role)
            if key and key.group(1).replace("的", "") in old:
                continue
            revised = old.rstrip("。") + "；" + role + "。"
            if len(revised) <= 100:
                items[index]["texts"]["zh"] = revised
                warnings.append("An explicit later role was appended from the same list member")
            break
    return warnings


def _source_examples(transcript: dict) -> list[dict]:
    segments = transcript["segments"]
    result = []
    for index, segment in enumerate(segments):
        if not re.search(r"如(?!果)", segment["text"]):
            continue
        start = max(0, index - 2)
        if any(mark in segments[pos]["text"] for pos in range(start, index)
               for mark in ("？", "?", "！", "!")):
            continue
        chunk = segments[start:min(len(segments), index + 3)]
        combined = "".join(s["text"] for s in chunk)
        marker = re.search(r"如(?!果)", combined)
        if not marker:
            continue
        end = combined.find("等", marker.end())
        if end < 0 or end - marker.start() > 65:
            continue
        part = combined[marker.start():end + 1]
        if "、" not in part and "和" not in part:
            continue
        text = re.sub(r"[。！!？?]", "", combined[:end + 1]).strip(" ，、")
        if re.search(r"([\u4e00-\u9fff]{2,8})\1", text):
            continue
        if marker.start() > 0 and combined[marker.start() - 1] != "比":
            where = text.find("如")
            if where > 0:
                text = text[:where].rstrip("，") + "，" + text[where:]
        text = "原文举例：" + text + "。"
        if len(text) > 100:
            continue
        used, refs = 0, []
        for source in chunk:
            if used >= end + 1:
                break
            refs.append(source["id"])
            used += len(source["text"])
        if 1 <= len(refs) <= 4:
            result.append({"texts": {"zh": text}, "segment_ids": refs})
        if len(result) == 2:
            break
    return result


def append_list_details(minutes: dict, transcript: dict, candidate: NumberedList,
                        raw_items: list[tuple[str, list[str]]]) -> list[str]:
    next_id = _next_claim_id(minutes)
    additions = []
    warnings = []
    for text, refs in raw_items:
        for found in reversed(list(UNSEGMENTED_EXAMPLES.finditer(text))):
            examples = found.group(1)
            if (len(re.findall(r"[\u4e00-\u9fff]", examples)) >= 5 and
                    not re.search(r"[、，,和及等]", examples)):
                text = text[:found.start()] + "，" + text[found.end():]
                warnings.append("Unsegmented ASR examples omitted from list detail")
        additions.append({"claim_id": f"claim_{next_id:04d}", "texts": {"zh": text},
                          "segment_ids": refs})
        next_id += 1
    warnings += _complete_explicit_roles(candidate, additions)
    minutes["abstract"].extend(additions)
    for example in _source_examples(transcript):
        example["claim_id"] = f"claim_{next_id:04d}"
        next_id += 1
        minutes["abstract"].append(example)
    return warnings
