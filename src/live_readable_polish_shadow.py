"""L42: source-checked, reversible shadow polishing of L41 readable turns.

This module never writes into a completed run or its official output directory.
Only text inside an existing turn may change; all model proposals are untrusted.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import time
import unicodedata

from boundary_lexical import phonetic_distance
from live_readable_l37 import _source, project, render, turns

POLICY = "l42_polish_shadow_v1"
CHOICE_POLICY = "l42_polish_grouped_repeat_choices_v5"
MODEL_SHA256 = "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"
PUNCT = set("，。！？；：、,.!?;:…—-()（）《》“”‘’ \t\n")
PROTECTED = ("不是", "不能", "不会", "没有", "没", "不", "无", "别", "如果", "假如", "可能",
             "应该", "必须", "同意", "不同意", "负责", "完成", "待完成", "一期", "二期", "三期", "四期",
             "中止", "终止", "政治", "政府", "是的", "听明白了")
REPLY = ("是的", "不是", "对", "嗯", "好", "可以", "同意", "不同意", "听明白了")


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


@dataclass
class Source:
    manifest: dict
    projection: dict
    rows: list[dict]
    readable_path: Path
    hashes: dict[str, str]


def load_source(run: Path, shadow_dir: Path | None = None) -> Source:
    manifest_path = run / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status") not in ("completed", "completed_with_warnings"):
        raise ValueError("source run is not complete")
    output_dir = Path(manifest["output_dir"])
    for name, expected in {**manifest["artifact_hashes"], **manifest["output_hashes"]}.items():
        location = output_dir / name if name in manifest["output_hashes"] else run / name
        if file_hash(location) != expected:
            raise ValueError(f"source hash mismatch: {name}")
    if shadow_dir:
        if manifest["schema_version"] not in ("3.1", "4.1"):
            raise ValueError("historical shadow requires old run schema")
        projection_path = shadow_dir / "readable_turns.shadow.v1.json"
        readable_path = shadow_dir / "meeting_readable_transcript.md"
        projection = json.loads(projection_path.read_text(encoding="utf-8"))
        if (projection.get("schema_version") != "readable_turns.shadow.v1"
                or projection.get("policy_version") != "l37_shadow_v1"
                or projection.get("source_run_id") != manifest["run_id"]
                or projection.get("source_manifest_sha256") != file_hash(manifest_path)):
            raise ValueError("shadow projection does not bind to source run")
        # Historical projection has no manifest hash of its own, so verify all
        # source refs and bytes against the already hashed v3 readable blocks.
        _, blocks, _ = _source(run)
        parts = [part for row in projection["turns"] for part in row["parts"]]
        if len(parts) != len(blocks):
            raise ValueError("shadow projection omits source blocks")
        for part, block in zip(parts, blocks):
            if (part.get("block_id") != block["block_id"] or part.get("text") != block["text"]
                    or part.get("source_ref") != block["source_refs"][0]
                    or part.get("capture_index") != block["capture_index"]):
                raise ValueError("shadow source part mismatch")
        regenerated_parts, _ = project(blocks)
        if turns(regenerated_parts) != projection["turns"]:
            raise ValueError("shadow turns differ from L37 rule projection")
    else:
        if manifest["schema_version"] not in ("3.2", "4.2"):
            raise ValueError("formal source requires L41 run schema")
        projection_path = run / "readable_turns.v1.json"
        if file_hash(projection_path) != manifest["artifact_hashes"][projection_path.name]:
            raise ValueError("formal readable projection hash mismatch")
        projection = json.loads(projection_path.read_text(encoding="utf-8"))
        if projection.get("schema_version") != "readable_turns.v1":
            raise ValueError("unsupported readable projection")
        readable_path = output_dir / "meeting_readable_transcript.md"
    rows = projection["turns"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("no readable speech turns")
    if len({row["turn_id"] for row in rows}) != len(rows):
        raise ValueError("duplicate turn IDs")
    for row in rows:
        if (not isinstance(row.get("parts"), list) or not row["parts"]
                or "".join(p["text"] for p in row["parts"]) != row["text"]):
            raise ValueError("readable row does not cover original parts")
    if readable_path.read_text(encoding="utf-8") != render(rows):
        raise ValueError("readable markdown differs from projection")
    return Source(manifest, projection, rows, readable_path, {
        "manifest": file_hash(manifest_path), "projection": file_hash(projection_path),
        "readable": file_hash(readable_path)})


def _same_capture(rows: list[dict], a: int, b: int) -> bool:
    return (rows[a]["capture_index"] == rows[b]["capture_index"]
            and rows[b]["start_ms"] - rows[a]["end_ms"] <= 1500)


def plan_windows(rows: list[dict], *, target: int = 220, max_chars: int = 320,
                 max_rows: int = 16, max_ms: int = 40000) -> list[tuple[int, int]]:
    windows = []
    start = 0
    while start < len(rows):
        end, chars = start, 0
        while end < len(rows):
            if end > start and (not _same_capture(rows, end - 1, end)
                                or end - start >= max_rows
                                or chars + len(rows[end]["text"]) > max_chars
                                or rows[end]["end_ms"] - rows[start]["start_ms"] > max_ms):
                break
            chars += len(rows[end]["text"])
            end += 1
            if chars >= target:
                break
        if end == start:  # A single long row remains intact, then token planner may split it.
            end = start + 1
        windows.append((start, end))
        start = end
    if len(windows) > 1:
        start, end = windows[-1]
        prev_start, prev_end = windows[-2]
        combined = sum(len(r["text"]) for r in rows[prev_start:end])
        if (sum(len(r["text"]) for r in rows[start:end]) < 80
                and _same_capture(rows, prev_end - 1, start)
                and combined <= max_chars and end - prev_start <= max_rows
                and rows[end - 1]["end_ms"] - rows[prev_start]["start_ms"] <= max_ms):
            windows[-2:] = [(prev_start, end)]
    return windows


def context_rows(rows: list[dict], edge: int, direction: int,
                 *, max_chars: int = 160, max_rows: int = 12,
                 max_ms: int = 30000) -> list[dict]:
    result = []
    cursor = edge - 1 if direction < 0 else edge
    chars = 0
    while 0 <= cursor < len(rows) and len(result) < max_rows:
        adjacent = cursor + 1 if direction < 0 else cursor - 1
        if (adjacent < 0 or adjacent >= len(rows)
                or not _same_capture(rows, min(cursor, adjacent), max(cursor, adjacent))):
            break
        row = rows[cursor]
        distance = (rows[edge]["start_ms"] - row["start_ms"] if direction < 0
                    else row["end_ms"] - rows[edge - 1]["end_ms"])
        if result and (chars + len(row["text"]) > max_chars or distance > max_ms):
            break
        result.append(row)
        chars += len(row["text"])
        if chars >= 80:
            break
        cursor += direction
    if direction < 0:
        result.reverse()
    return result


def _protected_tokens(text: str) -> list[str]:
    pattern = r"(?:\d+(?:[.,]\d+)?\s*(?:亿|万|元|期|%|％)?)|(?:[A-Za-z]+\d*)|(?:[“”‘’《》])"
    return re.findall(pattern, text) + [word for word in PROTECTED for _ in range(text.count(word))]


def _safe_punct(before: str, after: str) -> bool:
    return (all(char in PUNCT for char in before + after) and before != after
            and not any(char in before + after for char in "？?！!"))


def _safe_repeat(text: str, start: int, end: int, before: str, after: str) -> bool:
    if not before or any(word in before for word in REPLY):
        return False
    if 1 <= len(before) <= 3 and after == "" and before not in REPLY:
        return (text[max(0, start - len(before)):start] == before
                or text[end:end + len(before)] == before)
    return (after and 1 <= len(after) <= 3 and before == after * 2
            and after not in REPLY)


def validate_edit(edit: dict, row: dict, rows: list[dict], index: int,
                  terminology: set[str] | None = None) -> str | None:
    if set(edit) != {"turn_id", "start", "end", "before", "after", "type"}:
        return "invalid_fields"
    if edit["turn_id"] != row["turn_id"]:
        return "wrong_turn"
    start, end = edit["start"], edit["end"]
    if (type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(row["text"])
            or not isinstance(edit["before"], str) or not isinstance(edit["after"], str)
            or row["text"][start:end] != edit["before"]):
        return "source_coordinate_mismatch"
    before, after, kind = edit["before"], edit["after"], edit["type"]
    if kind == "PUNCT":
        if not _safe_punct(before, after):
            return "punctuation_scope"
    elif kind == "HOMOPHONE":
        if (not 1 <= len(before) == len(after) <= 4
                or any("CJK UNIFIED IDEOGRAPH" not in unicodedata.name(c, "") for c in before + after)
                or phonetic_distance(before, after) > 0.45):
            return "phonetic_scope"
        if any(word in before or word in after for word in PROTECTED):
            return "protected_word"
        evidence = terminology or set()
        for other in rows[max(0, index - 5):min(len(rows), index + 6)]:
            if other is not row and other["capture_index"] == row["capture_index"]:
                evidence.update(re.findall(r"[\u4e00-\u9fff]+", other["text"]))
        if after not in evidence and not any(after in phrase for phrase in evidence):
            return "no_baseline_term_evidence"
    elif kind == "DISFLUENCY":
        if not _safe_repeat(row["text"], start, end, before, after):
            return "repeat_scope"
    else:
        return "unsupported_edit_type"
    proposed = row["text"][:start] + after + row["text"][end:]
    if sorted(_protected_tokens(proposed)) != sorted(_protected_tokens(row["text"])):
        return "protected_content_change"
    if any(p.get("protected_reply") and p["text"] == before for p in row["parts"]):
        return "protected_reply"
    return None


def accept_edits(proposed: object, rows: list[dict], start: int, end: int,
                 *, terminology: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    if not isinstance(proposed, dict) or set(proposed) != {"edits"} or not isinstance(proposed["edits"], list):
        raise ValueError("model output must be an edits object")
    by_id = {row["turn_id"]: i for i, row in enumerate(rows[start:end], start)}
    candidates = proposed["edits"]
    if len(candidates) > 3 * (end - start):
        raise ValueError("too many edits")
    accepted, rejected = [], []
    occupied: dict[str, list[tuple[int, int]]] = {}
    count: dict[str, int] = {}
    for edit in candidates:
        if not isinstance(edit, dict):
            rejected.append({"edit": edit, "reason": "invalid_edit"})
            continue
        i = by_id.get(edit.get("turn_id"))
        if i is None:
            rejected.append({"edit": edit, "reason": "outside_target"})
            continue
        row = rows[i]
        reason = validate_edit(edit, row, rows, i, terminology)
        if reason is None:
            spans = occupied.setdefault(row["turn_id"], [])
            if any(not (edit["end"] <= a or edit["start"] >= b)
                   or (edit["start"] == edit["end"] == a == b)
                   for a, b in spans):
                reason = "overlapping_edit"
            elif count.get(row["turn_id"], 0) >= 3:
                reason = "row_edit_limit"
            elif sum(max(len(e["before"]), len(e["after"])) for e in accepted
                     if e["turn_id"] == row["turn_id"] and e["type"] != "PUNCT") + (
                         max(len(edit["before"]), len(edit["after"])) if edit["type"] != "PUNCT" else 0) > 8:
                reason = "row_character_limit"
        if reason:
            rejected.append({"edit": edit, "reason": reason})
        else:
            accepted.append(edit)
            occupied[row["turn_id"]].append((edit["start"], edit["end"]))
            count[row["turn_id"]] = count.get(row["turn_id"], 0) + 1
    return accepted, rejected


def compile_anchor_edits(proposed: object, rows: list[dict], start: int,
                         end: int) -> tuple[dict, list[dict]]:
    """Turn short, uniquely grounded phrases into exact original-text edits.

    The model never supplies trusted coordinates. Long/full-row rewrites and
    ambiguous repeated phrases fail closed before the normal edit validator.
    """
    if not isinstance(proposed, dict) or set(proposed) != {"edits"} or not isinstance(proposed["edits"], list):
        raise ValueError("model output must be an edits object")
    by_id = {row["turn_id"]: row for row in rows[start:end]}
    compiled, rejected = [], []
    for item in proposed["edits"]:
        reason = None
        if not isinstance(item, dict) or set(item) != {"turn_id", "before", "after"}:
            reason = "invalid_anchor_fields"
        elif item["turn_id"] not in by_id:
            reason = "outside_target"
        elif (not isinstance(item["before"], str) or not isinstance(item["after"], str)
              or not 1 <= len(item["before"]) <= 20 or len(item["after"]) > 20
              or item["before"] == item["after"]):
            reason = "anchor_scope"
        else:
            original = by_id[item["turn_id"]]["text"]
            before, after = item["before"], item["after"]
            if original.count(before) != 1:
                reason = "ambiguous_or_missing_anchor"
            else:
                location = original.index(before)
                prefix = 0
                while (prefix < min(len(before), len(after))
                       and before[prefix] == after[prefix]):
                    prefix += 1
                suffix = 0
                while (suffix < min(len(before) - prefix, len(after) - prefix)
                       and before[len(before) - 1 - suffix] == after[len(after) - 1 - suffix]):
                    suffix += 1
                old = before[prefix:len(before) - suffix if suffix else len(before)]
                new = after[prefix:len(after) - suffix if suffix else len(after)]
                if not old and not new:
                    reason = "no_local_difference"
                else:
                    edit_start = location + prefix
                    edit_end = edit_start + len(old)
                    if _safe_punct(old, new):
                        kind = "PUNCT"
                    elif _safe_repeat(original, edit_start, edit_end, old, new):
                        kind = "DISFLUENCY"
                    elif (1 <= len(old) == len(new) <= 4
                          and all("CJK UNIFIED IDEOGRAPH" in unicodedata.name(c, "")
                                  for c in old + new)
                          and phonetic_distance(old, new) <= 0.45):
                        kind = "HOMOPHONE"
                    else:
                        reason = "unclassified_local_change"
                    if reason is None:
                        compiled.append({"turn_id": item["turn_id"], "start": edit_start,
                                         "end": edit_end, "before": old,
                                         "after": new, "type": kind})
        if reason:
            rejected.append({"edit": item, "reason": reason})
    return {"edits": compiled}, rejected


def repeat_options(rows: list[dict], start: int, end: int) -> list[dict]:
    """Build exact, reversible choices; a small model only judges usefulness."""
    raw_options = []
    intentional = {"人人", "天天", "慢慢", "常常", "看看", "想想", "说说", "听听", "等等"}
    for row in rows[start:end]:
        if any(p.get("protected_reply") for p in row["parts"]):
            continue
        text = row["text"]
        occupied: set[int] = set()
        for index in range(len(text)):
            for size in (3, 2, 1):
                unit = text[index:index + size]
                if (len(unit) != size or index + 2 * size > len(text)
                        or text[index + size:index + 2 * size] != unit
                        or not all("CJK UNIFIED IDEOGRAPH" in unicodedata.name(c, "") for c in unit)
                        or unit in REPLY or unit * 2 in intentional
                        or any(pos in occupied for pos in range(index, index + 2 * size))):
                    continue
                option = {"turn_id": row["turn_id"], "start": index + size,
                          "end": index + 2 * size, "before": unit, "after": "",
                          "type": "DISFLUENCY"}
                if validate_edit(option, row, rows, rows.index(row)) is None:
                    raw_options.append(option)
                    occupied.update(range(index, index + 2 * size))
                break
    options = []
    cursor = 0
    by_id = {row["turn_id"]: row for row in rows[start:end]}
    while cursor < len(raw_options):
        first = raw_options[cursor]
        second = raw_options[cursor + 1] if cursor + 1 < len(raw_options) else None
        if (second is not None and first["turn_id"] == second["turn_id"]
                and len(first["before"]) == len(second["before"]) == 1
                and second["start"] == first["end"] + 1):
            row_text = by_id[first["turn_id"]]["text"]
            a, b = first["before"], second["before"]
            if a != b and row_text[first["start"] - 1:second["end"]] == a * 2 + b * 2:
                options.append({"id": f"e{len(options):03d}", "turn_id": first["turn_id"],
                                "start": first["start"] - 1, "end": second["end"],
                                "before": a * 2 + b * 2, "after": a + b,
                                "edits": [first, second]})
                cursor += 2
                continue
        options.append({"id": f"e{len(options):03d}", **first, "edits": [first]})
        cursor += 1
    return options


def apply_edits(rows: list[dict], edits: list[dict]) -> list[dict]:
    by_id: dict[str, list[dict]] = {}
    for edit in edits:
        by_id.setdefault(edit["turn_id"], []).append(edit)
    result = []
    for row in rows:
        text = row["text"]
        for edit in sorted(by_id.get(row["turn_id"], []), key=lambda e: (e["start"], e["end"]), reverse=True):
            text = text[:edit["start"]] + edit["after"] + text[edit["end"]:]
        result.append({**row, "text": text})
    return result


def edit_source_refs(row: dict, start: int, end: int) -> list[dict]:
    refs = []
    cursor = 0
    for part in row["parts"]:
        next_cursor = cursor + len(part["text"])
        touched = (start < next_cursor and end > cursor) if start < end else cursor <= start <= next_cursor
        if touched and part.get("source_ref") not in refs:
            refs.append(part.get("source_ref"))
        cursor = next_cursor
    return refs


def publish(output: Path, source: Source, candidate_rows: list[dict], audit: dict) -> None:
    if output.exists():
        raise FileExistsError(f"shadow output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".l42-staging-", dir=output.parent))
    try:
        (staging / "meeting_readable_transcript.md").write_bytes(source.readable_path.read_bytes())
        candidate = render(candidate_rows).replace("# 会议对话稿\n", "# 会议对话稿 · Qwen 润色候选（未审核）\n", 1)
        (staging / "meeting_readable_transcript_polished_candidate.md").write_text(candidate, encoding="utf-8")
        (staging / "readable_polish.shadow.v1.json").write_text(
            json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (staging / "comparison_report.md").write_text(_report(source, candidate_rows, audit), encoding="utf-8")
        for file in staging.iterdir():
            with file.open("rb") as stream:
                import os
                os.fsync(stream.fileno())
        staging.rename(output)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _report(source: Source, candidate_rows: list[dict], audit: dict) -> str:
    changed = [(a, b) for a, b in zip(source.rows, candidate_rows) if a["text"] != b["text"]]
    lines = ["# L42 规则稿与润色候选配对报告", "", f"- 源 run：`{source.manifest['run_id']}`",
             f"- 状态：`{audit['status']}`；更改行：{len(changed)}/{len(source.rows)}；"
             f"接受编辑：{len(audit['accepted_edits'])}；拒绝编辑：{len(audit['rejected_edits'])}",
             f"- 窗口／调用：{len(audit['windows'])}/{audit['model_calls']}；"
             f"模型启动：{audit['model_loads']}；总耗时：{audit['wall_seconds']:.1f} 秒", "",
             "## 逐行对照（待人工裁决）", ""]
    for old, new in changed:
        lines += [f"### {old['turn_id']}（{old['speaker_id']}，{old['start_ms']}–{old['end_ms']} ms）",
                  "", f"- 规则：{old['text']}", f"- 候选：{new['text']}", "- 盲评：待审", ""]
    if not changed:
        lines += ["无被接受的文字变化。", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--source-shadow-dir", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--max-windows", type=int, default=8)
    parser.add_argument("--window-timeout", type=int, default=120)
    parser.add_argument("--task-budget", type=int, default=600)
    args = parser.parse_args()
    started = time.monotonic()
    source = load_source(args.source_run, args.source_shadow_dir)
    if file_hash(args.model) != MODEL_SHA256:
        raise ValueError("Qwen3-4B model hash does not match asset lock")
    if args.output_dir.exists():
        existing = json.loads((args.output_dir / "readable_polish.shadow.v1.json").read_text(encoding="utf-8"))
        if (existing.get("source_hashes") != source.hashes
                or existing.get("policy_version") != CHOICE_POLICY
                or existing.get("model_sha256") != MODEL_SHA256
                or file_hash(args.output_dir / "meeting_readable_transcript.md") != source.hashes["readable"]):
            raise FileExistsError("existing shadow output belongs to different source or policy")
        replay = render(apply_edits(source.rows, existing["accepted_edits"])).replace(
            "# 会议对话稿\n", "# 会议对话稿 · Qwen 润色候选（未审核）\n", 1)
        if (args.output_dir / "meeting_readable_transcript_polished_candidate.md").read_text(encoding="utf-8") != replay:
            raise ValueError("existing shadow candidate failed audit replay")
        print(json.dumps({"status": "reused", "output_dir": str(args.output_dir),
                          "source_run_id": source.manifest["run_id"]}, ensure_ascii=False))
        return
    from live_readable_polish_model import (local_server, propose_choice_window,
                                            CHOICE_PROMPT_VERSION)
    windows = plan_windows(source.rows)
    current = [dict(row) for row in source.rows]
    accepted_all, rejected_all, stats = [], [], []
    calls = loads = 0
    server = None
    failed_server = False
    if windows:
        with local_server(args.server, args.model) as server:
            loads = 1
            for window_index, (start, end) in enumerate(windows):
                item = {"index": window_index, "start": start, "end": end,
                        "target_chars": sum(len(r["text"]) for r in source.rows[start:end])}
                if failed_server or window_index >= args.max_windows or time.monotonic() - started >= args.task_budget:
                    item["status"] = "model_unavailable" if failed_server else "budget_exhausted"
                    stats.append(item)
                    continue
                left = context_rows(source.rows, start, -1)
                right = context_rows(source.rows, end, 1)
                item.update(left_chars=sum(len(r["text"]) for r in left),
                            right_chars=sum(len(r["text"]) for r in right))
                options = repeat_options(source.rows, start, end)
                item["offered_options"] = len(options)
                item["options"] = options
                if not options:
                    item["status"] = "no_candidate"
                    stats.append(item)
                    continue
                try:
                    calls += 1
                    selected, timings = propose_choice_window(
                        server, source.rows, current, start, end, left, right, options,
                        timeout=min(args.window_timeout,
                                    max(1, int(args.task_budget - (time.monotonic() - started)))))
                    selected_ids = selected.get("accept_ids")
                    if (not isinstance(selected_ids, list)
                            or len(selected_ids) != len(set(selected_ids))
                            or any(id_ not in {option["id"] for option in options} for id_ in selected_ids)):
                        raise ValueError("invalid model choice IDs")
                    item["selected_ids"] = selected_ids
                    proposed = {"edits": [edit for option in options if option["id"] in selected_ids
                                          for edit in option["edits"]]}
                    accepted, rejected = accept_edits(proposed, source.rows, start, end)
                    current = apply_edits(current, accepted)
                    accepted_all.extend(accepted)
                    rejected_all.extend(rejected)
                    item.update(status="completed", accepted=len(accepted), rejected=len(rejected), **timings)
                except Exception as exc:
                    item.update(status="invalid_model_output" if isinstance(exc, ValueError) else "model_timeout",
                                error_type=type(exc).__name__)
                    if not server.is_alive():
                        failed_server = True
                        item["status"] = "model_unavailable"
                stats.append(item)
    status = ("completed_with_skips" if any(s["status"] not in ("completed", "no_candidate") for s in stats)
              else "completed_no_edits" if not accepted_all else "completed")
    by_id = {row["turn_id"]: row for row in source.rows}
    accepted_audit = [{**edit, "source_refs": edit_source_refs(by_id[edit["turn_id"]],
                                                               edit["start"], edit["end"])}
                      for edit in accepted_all]
    audit = {"schema_version": "readable_polish.shadow.v1", "policy_version": CHOICE_POLICY,
             "prompt_version": CHOICE_PROMPT_VERSION, "status": status,
             "attempt_id": args.output_dir.name,
             "strategy_sha256": canonical_hash({"policy": CHOICE_POLICY, "prompt": CHOICE_PROMPT_VERSION,
                                                "max_windows": args.max_windows,
                                                "window_timeout": args.window_timeout,
                                                "task_budget": args.task_budget}),
             "source_run_id": source.manifest["run_id"], "source_hashes": source.hashes,
             "model_sha256": MODEL_SHA256, "runner_sha256": file_hash(args.server),
             "rows": len(source.rows), "source_blocks": source.projection.get("source_blocks"),
             "model_loads": loads, "model_calls": calls, "windows": stats,
             "model_startup_seconds": server.startup_seconds if server else None,
             "model_peak_rss_bytes": server.peak_child_rss_bytes if server else None,
             "model_pageouts": "not_measured",
             "accepted_edits": accepted_audit, "rejected_edits": rejected_all,
             "turns": [{"turn_id": old["turn_id"], "capture_index": old["capture_index"],
                        "start_ms": old["start_ms"], "end_ms": old["end_ms"],
                        "speaker_id": old["speaker_id"], "original_text": old["text"],
                        "candidate_text": new["text"],
                        "source_refs": [part.get("source_ref") for part in old["parts"]]}
                       for old, new in zip(source.rows, current)],
             "wall_seconds": round(time.monotonic() - started, 3)}
    publish(args.output_dir, source, current, audit)
    print(json.dumps({k: v for k, v in audit.items()
                      if k not in ("accepted_edits", "rejected_edits", "windows", "turns")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
