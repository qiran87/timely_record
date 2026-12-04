"""L45 shadow: one contextual rewrite request per bounded readable-turn window."""

from __future__ import annotations

import argparse
from collections import Counter
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

from live_readable_l37 import render
from live_readable_polish_l45_model import PROMPT_VERSION, propose_window
from live_readable_polish_l45_units import assemble_rows, split_rows
from live_readable_polish_model import local_server
from live_readable_polish_shadow import (MODEL_SHA256, PROTECTED, PUNCT, canonical_hash,
                                         context_rows, edit_source_refs, file_hash,
                                         load_source, plan_windows)

POLICY = "l45_unified_context_rewrite_shadow_v6"
SCHEMA = "readable_rewrite.shadow.v1"
FACT_RE = re.compile(
    r"[\u4e00-\u9fff]{1,6}(?:公司|集团|大学|学院|先生|女士|经理|总)"
    r"|[一二三四五六七八九十两百千万亿零]+(?:期|个|年|月|天|亿|万|元)"
    r"|\d+(?:[.,]\d+)?(?:亿|万|元|期|%|％)?|[A-Za-z]+\d*")
ACK_RE = re.compile(r"对{2,}|是的|听明白了|嗯{2,}")
FACT_TERMS = ("甲方", "乙方", "中止", "终止", "同意", "不同意", "没有", "不会",
              "不能", "可能", "必须", "应该", "负责", "如果", "今天", "明天", "昨天",
              "现在", "以后", "之前", "上周", "下周", "我", "你", "他", "她", "它", "您")
HAN_RE = re.compile(r"[\u4e00-\u9fff]")
CONTRADICTORY_MODAL_RE = re.compile(r"(?:不会|不能|没有|不是).{0,4}(?:会|能|有|是)")
NUMBERED_LEAD_IN_RE = re.compile(r"第[一二三四五六七八九十]+呢")


def _normalized_repeated_negation(text: str) -> str:
    return re.sub(r"(不|没)\1+", r"\1", text)


def _meaning_chars(text: str) -> str:
    return "".join(char for char in text if char not in PUNCT and not char.isspace())


def _added_han(original: str, candidate: str) -> int:
    a = Counter(HAN_RE.findall(original))
    b = Counter(HAN_RE.findall(candidate))
    return sum((b - a).values())


def _term_count(text: str, term: str) -> int:
    # “其他” is a lexical word; its 他 is not a speaker/person pronoun.
    if term == "他":
        return len(re.findall(r"(?<!其)他", text))
    return text.count(term)


def _fact_tokens(text: str) -> list[str]:
    # Collapse an obvious numeric-classifier stutter solely for comparing
    # protected fact tokens. The source text itself remains untouched.
    normalized = re.sub(r"([一二三四五六七八九十两百千万亿零])\1+(?=个)", r"\1", text)
    normalized = re.sub(r"(?<=[一二三四五六七八九十两百千万亿零])个个+(?!个)", "个", normalized)
    return FACT_RE.findall(normalized)


def _context_support(rows: list[dict], row_index: int, phrase: str) -> list[str]:
    if len(phrase) < 2 or not all(HAN_RE.fullmatch(char) for char in phrase):
        return []
    row = rows[row_index]
    return [other["turn_id"] for other in rows[max(0, row_index - 5):min(len(rows), row_index + 6)]
            if other["capture_index"] == row["capture_index"] and phrase in other["text"]]


def validate_revision(original: dict, candidate: str, rows: list[dict],
                      row_index: int) -> tuple[dict | None, str | None]:
    before = original["text"]
    if not isinstance(candidate, str) or not candidate or "\n" in candidate or "\r" in candidate:
        return None, "invalid_or_multiline_text"
    if candidate == before:
        return None, "unchanged_submission"
    if len(before) <= 8 or any(part.get("protected_reply") for part in original["parts"]):
        return None, "short_or_protected_reply"
    # A garbled negative followed by a positive modal is ambiguous. Text-only
    # rewriting cannot decide which half the speaker intended.
    if CONTRADICTORY_MODAL_RE.search(before) and _meaning_chars(before) != _meaning_chars(candidate):
        return None, "ambiguous_negation"
    # Removing the final stop of a unit can silently glue it to the next unit
    # after lossless reassembly, without considering that boundary in validation.
    if before[-1] in "。！？" and candidate[-1] not in "。！？":
        return None, "terminal_boundary_removed"
    if len(candidate) > max(len(before) + 20, int(len(before) * 1.35)) or len(candidate) < int(len(before) * 0.65):
        return None, "length_scope"
    a, b = _normalized_repeated_negation(before), _normalized_repeated_negation(candidate)
    for term in PROTECTED + FACT_TERMS:
        if _term_count(a, term) != _term_count(b, term):
            return None, "protected_word_change"
    if _fact_tokens(before) != _fact_tokens(candidate):
        return None, "factual_token_change"
    if ACK_RE.findall(before) != ACK_RE.findall(candidate):
        return None, "independent_agreement_change"
    base, new = _meaning_chars(before), _meaning_chars(candidate)
    if not base or not new:
        return None, "empty_meaningful_text"
    common = sum((Counter(base) & Counter(new)).values())
    if common / len(base) < 0.65:
        return None, "source_coverage_low"
    added, deleted = _added_han(before, candidate), sum((Counter(base) - Counter(new)).values())
    if added > max(12, int(len(base) * 0.20)) or deleted > max(16, int(len(base) * 0.30)):
        return None, "lexical_change_scope"
    opcodes = [op for op in SequenceMatcher(None, before, candidate, autojunk=False).get_opcodes()
               if op[0] != "equal"]
    # Longer spoken clauses naturally need several small punctuation/stutter
    # edits. Coverage and protected-fact checks above remain the safety gates.
    if len(opcodes) > max(8, len(before) // 4):
        return None, "too_many_edit_regions"
    changes = []
    for operation, i1, i2, j1, j2 in opcodes:
        old, replacement = before[i1:i2], candidate[j1:j2]
        refs = edit_source_refs(original, i1, i2)
        support = _context_support(rows, row_index, replacement)
        changes.append({"operation": operation, "source_start": i1, "source_end": i2,
                        "before": old, "after": replacement, "source_refs": refs,
                        "matching_source_turn_ids": support})
    lexical = _meaning_chars(before) != _meaning_chars(candidate)
    return {"turn_id": original["turn_id"], "original_text": before,
            "source_turn_id": original.get("source_turn_id", original["turn_id"]),
            "candidate_text": candidate, "changes": changes,
            "review_state": "unverified_context_rewrite" if lexical else "punctuation_only",
            "lexical_addition_review_state": "unverified_text_inference" if added else None,
            "added_han": added, "source_coverage": round(common / len(base), 4)}, None


def _salvage_lead_in_comma(original: dict, proposed_text: str,
                           rows: list[dict], row_index: int,
                           rejection_reason: str) -> dict | None:
    """Retain only a model-proposed, source-verifiable numbered lead-in comma."""
    before = original["text"]
    if (not isinstance(proposed_text, str) or "\n" in proposed_text or "\r" in proposed_text
            or any(part.get("protected_reply") for part in original["parts"])):
        return None
    for match in NUMBERED_LEAD_IN_RE.finditer(before):
        at = match.end()
        if at >= len(before) or not "\u4e00" <= before[at] <= "\u9fff":
            continue
        anchor = match.group() + before[at]
        if before.count(anchor) != 1 or proposed_text.count(match.group() + "，" + before[at]) != 1:
            continue
        patched = before[:at] + "，" + before[at:]
        revision, reason = validate_revision(original, patched, rows, row_index)
        if revision and reason is None:
            revision["salvage_kind"] = "model_proposed_numbered_lead_in_comma"
            revision["salvaged_from_rejection"] = rejection_reason
            return revision
    return None


def accept_revisions(proposed: object, rows: list[dict], start: int,
                     end: int) -> tuple[list[dict], list[dict]]:
    if (not isinstance(proposed, dict) or set(proposed) != {"revisions"}
            or not isinstance(proposed["revisions"], list)):
        raise ValueError("L45 output must be a revisions object")
    by_id = {row["turn_id"]: (index, row) for index, row in enumerate(rows[start:end], start)}
    accepted, rejected = [], []
    seen = set()
    for item in proposed["revisions"]:
        reason = None
        salvaged = False
        if not isinstance(item, dict) or set(item) != {"turn_id", "rewritten_text"}:
            reason = "invalid_revision_fields"
        elif item["turn_id"] not in by_id:
            reason = "outside_target"
        elif item["turn_id"] in seen:
            reason = "duplicate_turn_id"
        else:
            seen.add(item["turn_id"])
            index, row = by_id[item["turn_id"]]
            result, reason = validate_revision(row, item["rewritten_text"], rows, index)
            if result:
                accepted.append(result)
            elif reason not in {"unchanged_submission", "short_or_protected_reply"}:
                salvage = _salvage_lead_in_comma(row, item["rewritten_text"],
                                                 rows, index, reason)
                if salvage:
                    accepted.append(salvage)
                    salvaged = True
        if reason:
            rejected.append({"proposal": item, "reason": reason,
                             "partial_salvage": salvaged})
    return accepted, rejected


def _candidate_rows(rows: list[dict], revisions: list[dict]) -> list[dict]:
    by_id = {item["turn_id"]: item["candidate_text"] for item in revisions}
    return [{**row, "text": by_id.get(row["turn_id"], row["text"])} for row in rows]


def _report(rows: list[dict], candidate_rows: list[dict], audit: dict) -> str:
    by_id = {row["turn_id"]: row for row in rows}
    unit_map = audit["unit_map"]
    partial = sum(bool(item.get("partial_salvage")) for item in audit["rejected_revisions"])
    lines = ["# L45 统一句段改写逐行对照", "",
             f"- 模型加载 {audit['model_loads']} 次、请求 {audit['model_calls']} 次、"
             f"总耗时 {audit['wall_seconds']:.1f} 秒。",
             f"- 模型提交 {audit['proposed_rows']} 个句段；完整接受"
             f" {len(audit['accepted_revisions']) - partial} 个、仅保留安全标点 {partial} 个、"
             f"完全拒绝 {len(audit['rejected_revisions']) - partial} 个。",
             "- 本文件是未核实影子候选，新增文字和改词须结合原音或可靠人工参考裁决。",
             "", "## 全程窗口执行记录", "",
             "| 窗口 | 音频范围 | 目标句段 | 模型状态 | 提议 | 接受 | 拒绝 | 模型用时 |",
             "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |"]
    for window in audit["windows"]:
        units = unit_map[window["start"]:window["end"]]
        first = by_id[units[0]["source_turn_id"]]
        last = by_id[units[-1]["source_turn_id"]]
        lines.append(
            f"| {window['index'] + 1} | {first['start_ms'] / 1000:.2f}–{last['end_ms'] / 1000:.2f} 秒"
            f" | {len(units)} | {'已完成' if window['status'] == 'completed' else window['status']}"
            f" | {window.get('proposed', 0)}"
            f" | {window.get('accepted', 0)} | {window.get('rejected', 0)}"
            f" | {window.get('model_seconds', 0):.1f} 秒 |")
    lines += ["", "表中‘接受’包含只保留安全标点的部分采纳；该提议的其余词语改动仍计入‘拒绝’。",
              "没有被接受的窗口仍保留原文；模型调用和提议详见同目录 JSON 审计。", "",
              "## 已接受的逐行改写", ""]
    by_row = {}
    for item in audit["accepted_revisions"]:
        by_row.setdefault(item["source_turn_id"], []).append(item)
    for old, new in zip(rows, candidate_rows):
        if old["text"] == new["text"]:
            continue
        revisions = by_row[old["turn_id"]]
        lines += [f"## {old['turn_id']} · {old['speaker_id']} · {old['start_ms']}–{old['end_ms']} ms", "",
                  "- 原文：" + old["text"], "- 改写：" + new["text"],
                  f"- 改写句段 {len(revisions)} 个，新增汉字 {sum(r['added_han'] for r in revisions)} 个；"
                  f"状态 `{', '.join(sorted({r['review_state'] for r in revisions}))}`。", ""]
    if not by_row:
        lines += ["模型没有留下可接受的改写。", ""]
    return "\n".join(lines)


def _publish(output: Path, source, candidate_rows: list[dict], raw_rows: list[dict],
             audit: dict) -> None:
    if output.exists():
        raise FileExistsError("L45 output exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".l45-staging-", dir=output.parent))
    try:
        (stage / "meeting_readable_transcript.md").write_bytes(source.readable_path.read_bytes())
        rendered = render(candidate_rows).replace(
            "# 会议对话稿\n", "# 会议对话稿 · L45 上下文改写候选（未核实）\n", 1)
        (stage / "meeting_readable_transcript_rewritten_candidate.md").write_text(rendered, encoding="utf-8")
        raw_rendered = render(raw_rows).replace(
            "# 会议对话稿\n", "# 会议对话稿 · L45 模型原始改写试稿（未经保护验证）\n", 1)
        (stage / "meeting_readable_transcript_model_raw_review.md").write_text(
            raw_rendered, encoding="utf-8")
        (stage / "readable_rewrite.shadow.v1.json").write_text(
            json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (stage / "comparison_report.md").write_text(
            _report(source.rows, candidate_rows, audit), encoding="utf-8")
        for path in stage.iterdir():
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
        stage.rename(output)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def run(args) -> dict:
    started = time.monotonic()
    source = load_source(args.source_run, args.source_shadow_dir)
    if file_hash(args.model) != MODEL_SHA256:
        raise ValueError("Qwen3-4B asset hash mismatch")
    units = split_rows(source.rows)
    windows = plan_windows(units)
    accepted_all, rejected_all, raw_all, window_stats = [], [], [], []
    calls, loads, submitted = 0, 0, 0
    server = None
    with local_server(args.server, args.model) as server:
        loads = 1
        for wi, (start, end) in enumerate(windows):
            if args.only_turn and args.only_turn not in {row["source_turn_id"] for row in units[start:end]}:
                continue
            if args.only_turn:
                indexes = [i for i in range(start, end)
                           if units[i]["source_turn_id"] == args.only_turn]
                start, end = indexes[0], indexes[-1] + 1
            stat = {"index": wi, "start": start, "end": end,
                    "target_chars": sum(len(row["text"]) for row in units[start:end])}
            if wi >= args.max_windows or time.monotonic() - started >= args.task_budget:
                stat["status"] = "budget_exhausted"
                window_stats.append(stat)
                continue
            left = context_rows(units, start, -1)
            right = context_rows(units, end, 1)
            remaining = max(1, int(args.task_budget - (time.monotonic() - started)))
            try:
                calls += 1
                response, timing = propose_window(
                    server, units, _candidate_rows(units, accepted_all),
                    start, end, left, right,
                    timeout=min(args.window_timeout, remaining))
                submitted += len(response["revisions"])
                raw_all.extend(response["revisions"])
                accepted, rejected = accept_revisions(response, units, start, end)
                accepted_all.extend(accepted)
                rejected_all.extend(rejected)
                stat.update(status="completed", proposed=len(response["revisions"]),
                            accepted=len(accepted), rejected=len(rejected), **timing)
            except Exception as exc:
                stat.update(status="model_or_validation_failed", error_type=type(exc).__name__)
            window_stats.append(stat)
    candidate_rows = assemble_rows(source.rows, units, accepted_all)
    raw_by_id = {}
    source_ids = {row["turn_id"] for row in units}
    for item in raw_all:
        if (isinstance(item, dict) and item.get("turn_id") in source_ids
                and isinstance(item.get("rewritten_text"), str)
                and item["rewritten_text"] and "\n" not in item["rewritten_text"]):
            raw_by_id.setdefault(item["turn_id"], item["rewritten_text"])
    raw_unit_revisions = [{"turn_id": unit_id, "candidate_text": text}
                          for unit_id, text in raw_by_id.items()]
    raw_rows = assemble_rows(source.rows, units, raw_unit_revisions)
    audit = {"schema_version": SCHEMA, "policy_version": POLICY,
             "prompt_version": PROMPT_VERSION,
             "status": "partial_probe" if args.only_turn else "completed_with_skips"
             if any(w["status"] != "completed" for w in window_stats)
             else "completed" if accepted_all else "completed_no_edits",
             "source_run_id": source.manifest["run_id"], "source_hashes": source.hashes,
             "model_sha256": MODEL_SHA256, "runner_sha256": file_hash(args.server),
             "strategy_sha256": canonical_hash({"policy": POLICY, "prompt": PROMPT_VERSION,
                                                "window_timeout": args.window_timeout,
                                                "task_budget": args.task_budget}),
             "model_loads": loads, "model_calls": calls,
             "model_startup_seconds": server.startup_seconds if server else None,
             "model_peak_rss_bytes": server.peak_child_rss_bytes if server else None,
             "model_pageouts": "not_measured", "windows": window_stats,
             "proposed_rows": submitted, "raw_model_revisions": raw_all,
             "accepted_revisions": accepted_all, "rejected_revisions": rejected_all,
             "rows": len(source.rows), "sentence_units": len(units),
             "unit_map": [{"turn_id": unit["turn_id"], "source_turn_id": unit["source_turn_id"],
                           "source_start": unit["source_start"], "source_end": unit["source_end"]}
                          for unit in units],
             "source_blocks": source.projection.get("source_blocks"),
             "turns": [{"turn_id": old["turn_id"], "speaker_id": old["speaker_id"],
                        "start_ms": old["start_ms"], "end_ms": old["end_ms"],
                        "original_text": old["text"], "candidate_text": new["text"]}
                       for old, new in zip(source.rows, candidate_rows)],
             "wall_seconds": round(time.monotonic() - started, 3)}
    _publish(args.output_dir, source, candidate_rows, raw_rows, audit)
    return {key: audit[key] for key in ("policy_version", "status", "model_calls",
                                       "model_loads", "proposed_rows", "wall_seconds",
                                       "model_peak_rss_bytes")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--source-shadow-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--only-turn")
    parser.add_argument("--max-windows", type=int, default=8)
    parser.add_argument("--window-timeout", type=int, default=180)
    parser.add_argument("--task-budget", type=int, default=1200)
    args = parser.parse_args()
    print(json.dumps(run(args), ensure_ascii=False))


if __name__ == "__main__":
    main()
