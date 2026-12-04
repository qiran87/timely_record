"""L43 shadow: separate punctuation and contextual word proposals, never rewrite a run."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import unicodedata

from live_readable_l37 import render
from live_readable_polish_shadow import (
    MODEL_SHA256, PROTECTED, _protected_tokens, _safe_punct, apply_edits,
    canonical_hash, context_rows, edit_source_refs, file_hash, load_source,
    plan_windows,
)

POLICY = "l43_punct_context_word_shadow_v1"
CHOICE_POLICY = "l43_punct_context_word_source_options_v2"
SCHEMA = "readable_polish.shadow.v1"
SEMANTIC_ATOMS = set("我你他她它您咱们一二三四五六七八九十百千万亿零两有是能会要须应很太更最")
SEMANTIC_PHRASES = ("因为", "所以", "但是", "或者", "还是", "虽然", "而且", "如果",
                    "多少", "哪些", "已经", "正在", "以后", "之前")


def context_word_evidence(rows: list[dict], index: int, start: int,
                          end: int, after: str) -> dict | None:
    """Find an actual unchanged source phrase that supports the proposed form.

    This is text corroboration, not a claim about the original audio.
    """
    row = rows[index]
    candidate = row["text"][:start] + after + row["text"][end:]
    observed = []
    for other in rows[max(0, index - 5):min(len(rows), index + 6)]:
        if other["capture_index"] == row["capture_index"]:
            observed.append(other)
    choices = []
    for left in range(0, 5):
        for right in range(0, 5):
            a, b = start - left, start + len(after) + right
            if a < 0 or b > len(candidate) or not 2 <= b - a <= 8:
                continue
            phrase = candidate[a:b]
            if not all("CJK UNIFIED IDEOGRAPH" in unicodedata.name(c, "") for c in phrase):
                continue
            for other in observed:
                if phrase in other["text"]:
                    choices.append((len(phrase), other["turn_id"], phrase))
    if not choices:
        return None
    choices.sort(key=lambda x: (-x[0], x[1], x[2]))
    _, turn_id, phrase = choices[0]
    return {"source": "unchanged_baseline_text", "turn_id": turn_id, "phrase": phrase}


def compile_phase(proposed: object, rows: list[dict], start: int, end: int,
                  phase: str) -> tuple[list[dict], list[dict]]:
    if phase not in ("punct", "context_word"):
        raise ValueError("invalid phase")
    if not isinstance(proposed, dict) or set(proposed) != {"edits"} or not isinstance(proposed["edits"], list):
        raise ValueError("model output must be an edits object")
    by_id = {row["turn_id"]: (i, row) for i, row in enumerate(rows[start:end], start)}
    accepted, rejected = [], []
    for item in proposed["edits"]:
        reason = None
        if not isinstance(item, dict) or set(item) != {"turn_id", "before", "after"}:
            reason = "invalid_fields"
        elif item["turn_id"] not in by_id:
            reason = "outside_target"
        elif (not isinstance(item["before"], str) or not isinstance(item["after"], str)
              or not 1 <= len(item["before"]) <= 24 or len(item["after"]) > 24
              or item["before"] == item["after"]):
            reason = "anchor_scope"
        else:
            i, row = by_id[item["turn_id"]]
            before, after = item["before"], item["after"]
            if row["text"].count(before) != 1:
                reason = "ambiguous_or_missing_anchor"
            else:
                location = row["text"].index(before)
                prefix = 0
                while (prefix < min(len(before), len(after))
                       and before[prefix] == after[prefix]):
                    prefix += 1
                suffix = 0
                while (suffix < min(len(before) - prefix, len(after) - prefix)
                       and before[-1 - suffix] == after[-1 - suffix]):
                    suffix += 1
                old = before[prefix:len(before) - suffix if suffix else len(before)]
                new = after[prefix:len(after) - suffix if suffix else len(after)]
                offset = location + prefix
                if phase == "punct":
                    if not _safe_punct(old, new):
                        reason = "not_punctuation_only"
                    else:
                        edit = {"turn_id": item["turn_id"], "start": offset,
                                "end": offset + len(old), "before": old, "after": new,
                                "type": "PUNCT", "phase": phase}
                else:
                    if (not 1 <= len(old) == len(new) <= 4
                            or not all("CJK UNIFIED IDEOGRAPH" in unicodedata.name(c, "")
                                       for c in old + new)):
                        reason = "not_equal_length_han_substitution"
                    elif any(term in old or term in new for term in PROTECTED):
                        reason = "protected_word"
                    elif any(char in SEMANTIC_ATOMS for char in old + new):
                        reason = "pronoun_quantity_or_modality_change"
                    elif any(row["text"].count(term) !=
                             (row["text"][:offset] + new + row["text"][offset + len(old):]).count(term)
                             for term in SEMANTIC_PHRASES):
                        reason = "discourse_or_temporal_phrase_change"
                    elif re.search(r"(?:总|先生|女士|有限公司|集团)",
                                   row["text"][max(0, offset - 3):min(len(row["text"]), offset + len(old) + 3)]):
                        reason = "possible_person_or_organization_name"
                    else:
                        evidence = context_word_evidence(rows, i, offset, offset + len(old), new)
                        if evidence is None:
                            reason = "no_matching_source_phrase"
                        else:
                            edit = {"turn_id": item["turn_id"], "start": offset,
                                    "end": offset + len(old), "before": old, "after": new,
                                    "type": "CONTEXT_WORD", "phase": phase,
                                    "evidence": evidence,
                                    "review_state": "requires_audio_or_human_reference"}
                if reason is None:
                    accepted.append(edit)
        if reason:
            rejected.append({"phase": phase, "proposal": item, "reason": reason})
    return accepted, rejected


def accept_compiled(edits: list[dict], rows: list[dict], start: int,
                    end: int) -> tuple[list[dict], list[dict]]:
    by_id = {row["turn_id"]: row for row in rows[start:end]}
    accepted, rejected = [], []
    occupied: dict[str, list[tuple[int, int]]] = {}
    for edit in edits:
        row = by_id.get(edit["turn_id"])
        reason = None
        if row is None:
            reason = "outside_target"
        else:
            spans = occupied.setdefault(row["turn_id"], [])
            if any(not (edit["end"] <= a or edit["start"] >= b) for a, b in spans):
                reason = "overlapping_edit"
            elif sum(e["turn_id"] == row["turn_id"] for e in accepted) >= 3:
                reason = "row_edit_limit"
            elif (sum(len(e["before"]) for e in accepted
                      if e["turn_id"] == row["turn_id"] and e["type"] == "CONTEXT_WORD")
                  + (len(edit["before"]) if edit["type"] == "CONTEXT_WORD" else 0)) > 8:
                reason = "row_word_change_limit"
            elif any(p.get("protected_reply") for p in row["parts"]):
                reason = "protected_reply"
            else:
                candidate = row["text"][:edit["start"]] + edit["after"] + row["text"][edit["end"]:]
                if sorted(_protected_tokens(candidate)) != sorted(_protected_tokens(row["text"])):
                    reason = "protected_content_change"
        if reason:
            rejected.append({"phase": edit["phase"], "proposal": edit, "reason": reason})
        else:
            accepted.append(edit)
            occupied[row["turn_id"]].append((edit["start"], edit["end"]))
    return accepted, rejected


def _candidate(source_rows: list[dict], accepted: list[dict]) -> list[dict]:
    return apply_edits(source_rows, accepted)


def _report(source, candidate_rows: list[dict], audit: dict) -> str:
    lines = ["# L43 双通道润色影子评测", "",
             f"- 源 run：`{source.manifest['run_id']}`",
             f"- 状态：`{audit['status']}`；模型加载 {audit['model_loads']} 次，调用 {audit['model_calls']} 次，"
             f"总耗时 {audit['wall_seconds']:.1f} 秒。",
             f"- 接受标点 {sum(e['type']=='PUNCT' for e in audit['accepted_edits'])} 处；"
             f"上下文错词 {sum(e['type']=='CONTEXT_WORD' for e in audit['accepted_edits'])} 处，"
             "**全部仍待人工或音频核实**。", "", "## 逐行差异", ""]
    if audit.get("revalidation_only"):
        lines[5:5] = ["- 本候选重验了前一轮已记录的模型选择；本次未重新调用模型，耗时为原模型运行总耗时。"]
    for old, new in zip(source.rows, candidate_rows):
        if old["text"] == new["text"]:
            continue
        edits = [e for e in audit["accepted_edits"] if e["turn_id"] == old["turn_id"]]
        lines += [f"### {old['turn_id']}（{old['speaker_id']}，{old['start_ms']}–{old['end_ms']} ms）",
                  "", f"- 规则：{old['text']}", f"- 候选：{new['text']}",
                  "- 编辑：" + "；".join(f"{e['type']} `{e['before']}`→`{e['after']}`"
                                        + (f"（原文证据：{e['evidence']['turn_id']}）" if 'evidence' in e else "")
                                        for e in edits),
                  "- 人工／音频裁决：待核", ""]
    if len(lines) < 12:
        lines += ["无文字变化。", ""]
    return "\n".join(lines)


def publish(output: Path, source, candidate_rows: list[dict], audit: dict) -> None:
    if output.exists():
        raise FileExistsError("L43 shadow output already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".l43-staging-", dir=output.parent))
    try:
        (temp / "meeting_readable_transcript.md").write_bytes(source.readable_path.read_bytes())
        rendered = render(candidate_rows).replace(
            "# 会议对话稿\n", "# 会议对话稿 · L43 标点与错词润色候选（未核实）\n", 1)
        (temp / "meeting_readable_transcript_polished_candidate.md").write_text(rendered, encoding="utf-8")
        (temp / "readable_polish.shadow.v1.json").write_text(
            json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (temp / "comparison_report.md").write_text(_report(source, candidate_rows, audit), encoding="utf-8")
        for path in temp.iterdir():
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
        temp.rename(output)
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def run(args) -> dict:
    from live_readable_polish_l43_model import (PROMPT_VERSION, CHOICE_PROMPT_VERSION,
                                                propose_phase, select_options)
    from live_readable_polish_model import local_server

    mode = getattr(args, "mode", "free")
    if mode not in ("free", "choices"):
        raise ValueError("invalid L43 mode")
    policy = POLICY if mode == "free" else CHOICE_POLICY
    prompt_version = PROMPT_VERSION if mode == "free" else CHOICE_PROMPT_VERSION
    if mode == "choices":
        from live_readable_polish_l43_candidates import (context_word_options,
                                                          punctuation_options)

    started = time.monotonic()
    source = load_source(args.source_run, args.source_shadow_dir)
    if file_hash(args.model) != MODEL_SHA256:
        raise ValueError("Qwen3-4B model hash does not match asset lock")
    if args.output_dir.exists():
        raise FileExistsError("L43 requires a new shadow output directory")
    windows = plan_windows(source.rows)
    accepted_all, rejected_all, window_stats = [], [], []
    calls = loads = 0
    server = None
    unavailable = False
    if windows:
        with local_server(args.server, args.model) as server:
            loads = 1
            for wi, (start, end) in enumerate(windows):
                stat = {"index": wi, "start": start, "end": end,
                        "target_chars": sum(len(r["text"]) for r in source.rows[start:end]),
                        "phases": []}
                if unavailable or wi >= args.max_windows or time.monotonic() - started >= args.task_budget:
                    stat["status"] = "model_unavailable" if unavailable else "budget_exhausted"
                    window_stats.append(stat)
                    continue
                left = context_rows(source.rows, start, -1)
                right = context_rows(source.rows, end, 1)
                stat["left_chars"] = sum(len(r["text"]) for r in left)
                stat["right_chars"] = sum(len(r["text"]) for r in right)
                compiled = []
                for phase in ("punct", "context_word"):
                    phase_stat = {"phase": phase}
                    options = None
                    if mode == "choices":
                        options = (punctuation_options(source.rows, start, end) if phase == "punct"
                                   else context_word_options(source.rows, start, end))
                        phase_stat["options"] = options
                        phase_stat["offered_options"] = len(options)
                        if not options:
                            phase_stat["status"] = "no_candidate"
                            stat["phases"].append(phase_stat)
                            continue
                    remaining = args.task_budget - (time.monotonic() - started)
                    if remaining <= 0:
                        phase_stat["status"] = "budget_exhausted"
                        stat["phases"].append(phase_stat)
                        continue
                    try:
                        calls += 1
                        if mode == "free":
                            response, timing = propose_phase(
                                server, source.rows, _candidate(source.rows, accepted_all),
                                start, end, left, right, phase,
                                timeout=min(args.window_timeout, max(1, int(remaining))))
                        else:
                            selected, timing = select_options(
                                server, source.rows, _candidate(source.rows, accepted_all),
                                start, end, left, right, phase, options,
                                timeout=min(args.window_timeout, max(1, int(remaining))))
                            phase_stat["selected_ids"] = selected["accept_ids"]
                            response = {"edits": [option["proposal"] for option in options
                                                  if option["id"] in selected["accept_ids"]]}
                        proposals, rejected = compile_phase(response, source.rows, start, end, phase)
                        compiled.extend(proposals)
                        rejected_all.extend(rejected)
                        phase_stat.update(status="completed", proposed=len(response["edits"]),
                                          compiled=len(proposals), rejected=len(rejected), **timing)
                    except Exception as exc:
                        phase_stat.update(status="invalid_model_output" if isinstance(exc, ValueError)
                                          else "model_timeout", error_type=type(exc).__name__)
                        if not server.is_alive():
                            unavailable = True
                            phase_stat["status"] = "model_unavailable"
                    stat["phases"].append(phase_stat)
                    if unavailable:
                        break
                accepted, rejected = accept_compiled(compiled, source.rows, start, end)
                accepted_all.extend(accepted)
                rejected_all.extend(rejected)
                stat["accepted"] = len(accepted)
                stat["status"] = ("completed" if all(p["status"] in ("completed", "no_candidate")
                                                       for p in stat["phases"])
                                  else "completed_with_skips")
                window_stats.append(stat)
    candidate_rows = _candidate(source.rows, accepted_all)
    by_id = {row["turn_id"]: row for row in source.rows}
    enriched = [{**edit, "source_refs": edit_source_refs(by_id[edit["turn_id"]],
                                                        edit["start"], edit["end"])}
                for edit in accepted_all]
    audit = {"schema_version": SCHEMA, "policy_version": policy,
             "prompt_version": prompt_version, "mode": mode,
             "status": "completed_with_skips" if any(w["status"] != "completed" for w in window_stats)
                       else "completed" if enriched else "completed_no_edits",
             "source_run_id": source.manifest["run_id"], "source_hashes": source.hashes,
             "model_sha256": MODEL_SHA256, "runner_sha256": file_hash(args.server),
             "attempt_id": args.output_dir.name,
             "strategy_sha256": canonical_hash({"policy": policy, "prompt": prompt_version,
                                                "window_timeout": args.window_timeout,
                                                "task_budget": args.task_budget}),
             "model_loads": loads, "model_calls": calls,
             "model_startup_seconds": server.startup_seconds if server else None,
             "model_peak_rss_bytes": server.peak_child_rss_bytes if server else None,
             "model_pageouts": "not_measured", "windows": window_stats,
             "rows": len(source.rows), "source_blocks": source.projection.get("source_blocks"),
             "accepted_edits": enriched, "rejected_edits": rejected_all,
             "turns": [{"turn_id": old["turn_id"], "capture_index": old["capture_index"],
                        "speaker_id": old["speaker_id"], "start_ms": old["start_ms"],
                        "end_ms": old["end_ms"], "original_text": old["text"],
                        "candidate_text": new["text"]}
                       for old, new in zip(source.rows, candidate_rows)],
             "wall_seconds": round(time.monotonic() - started, 3)}
    publish(args.output_dir, source, candidate_rows, audit)
    return {key: value for key, value in audit.items()
            if key not in ("accepted_edits", "rejected_edits", "turns", "windows")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--source-shadow-dir", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--max-windows", type=int, default=8)
    parser.add_argument("--window-timeout", type=int, default=120)
    parser.add_argument("--task-budget", type=int, default=900)
    parser.add_argument("--mode", choices=("free", "choices"), default="choices")
    args = parser.parse_args()
    print(json.dumps(run(args), ensure_ascii=False))


if __name__ == "__main__":
    main()
