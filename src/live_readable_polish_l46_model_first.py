"""Project saved Qwen rewrite replies without a semantic acceptance layer.

This is an explicit shadow comparator. A malformed proposal or source mismatch
fails the projection; no post-model rule changes or rejects plausible text.
"""

from __future__ import annotations

import argparse
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import shutil
import tempfile

from live_readable_l37 import render
from live_readable_polish_l45_units import assemble_rows, split_rows
from live_readable_polish_shadow import file_hash, load_source

POLICY = "l46_model_first_shadow_v1"
SCHEMA = "readable_rewrite.model_first_shadow.v1"


def validate_window_proposals(proposals: list, units: list[dict],
                              start: int, end: int) -> None:
    """Check only the output protocol and immutable source identity."""
    target = {unit["turn_id"] for unit in units[start:end]}
    seen = set()
    for item in proposals:
        if (not isinstance(item, dict) or set(item) != {"turn_id", "rewritten_text"}
                or item["turn_id"] not in target or item["turn_id"] in seen
                or not isinstance(item["rewritten_text"], str)
                or not item["rewritten_text"] or "\n" in item["rewritten_text"]
                or "\r" in item["rewritten_text"] or len(item["rewritten_text"]) > 480):
            raise ValueError("malformed, duplicated, or out-of-window model proposal")
        seen.add(item["turn_id"])


def project_model_first(source, source_audit: dict,
                        audit_path: Path | None = None) -> tuple[list[dict], dict]:
    units = split_rows(source.rows)
    expected_map = [{"turn_id": unit["turn_id"],
                     "source_turn_id": unit["source_turn_id"],
                     "source_start": unit["source_start"], "source_end": unit["source_end"]}
                    for unit in units]
    if (source_audit.get("source_run_id") != source.manifest["run_id"]
            or source_audit.get("source_hashes") != source.hashes
            or source_audit.get("unit_map") != expected_map
            or source_audit.get("sentence_units") != len(units)
            or len(source_audit.get("turns", [])) != len(source.rows)
            or any(old.get("turn_id") != row["turn_id"]
                   or old.get("original_text") != row["text"]
                   for old, row in zip(source_audit["turns"], source.rows))):
        raise ValueError("model audit does not match verified readable source")
    windows = source_audit.get("windows")
    raw = source_audit.get("raw_model_revisions")
    if not isinstance(windows, list) or not isinstance(raw, list):
        raise ValueError("model audit has no complete windows or proposals")
    covered = [i for window in windows for i in range(window["start"], window["end"])]
    if covered != list(range(len(units))) or any(w["status"] != "completed" for w in windows):
        raise ValueError("model audit did not process every sentence unit")
    proposal_cursor = 0
    revisions, window_stats = [], []
    for window in windows:
        start, end = window["start"], window["end"]
        count = window.get("proposed")
        if not isinstance(count, int) or count < 0 or proposal_cursor + count > len(raw):
            raise ValueError("invalid window proposal count")
        proposals = raw[proposal_cursor:proposal_cursor + count]
        proposal_cursor += count
        validate_window_proposals(proposals, units, start, end)
        target = {unit["turn_id"]: (index, unit)
                  for index, unit in enumerate(units[start:end], start)}
        for item in proposals:
            _, unit = target[item["turn_id"]]
            candidate = item["rewritten_text"]
            changes = [{"operation": tag, "before": unit["text"][a:b],
                        "after": candidate[c:d]}
                       for tag, a, b, c, d in
                       SequenceMatcher(None, unit["text"], candidate, autojunk=False).get_opcodes()
                       if tag != "equal"]
            revisions.append({"turn_id": unit["turn_id"],
                              "source_turn_id": unit["source_turn_id"],
                              "original_text": unit["text"],
                              "candidate_text": candidate,
                              "changed": candidate != unit["text"],
                              "review_state": "unverified_model_rewrite",
                              "changes": changes})
        window_stats.append({**window,
                             "changed": sum(r["changed"] for r in revisions[-count:]) if count else 0})
    if proposal_cursor != len(raw) or proposal_cursor != source_audit.get("proposed_rows"):
        raise ValueError("model proposal count mismatch")
    rows = assemble_rows(source.rows, units, revisions)
    if any((old["turn_id"], old["speaker_id"], old["start_ms"], old["end_ms"])
           != (new["turn_id"], new["speaker_id"], new["start_ms"], new["end_ms"])
           for old, new in zip(source.rows, rows)):
        raise ValueError("model-first projection changed readable row identity")
    audit = {"schema_version": SCHEMA, "policy_version": POLICY,
             "source_run_id": source.manifest["run_id"],
             "source_hashes": source.hashes,
             "source_model_audit_sha256": file_hash(audit_path) if audit_path else None,
             "model_sha256": source_audit.get("model_sha256"),
             "prompt_version": source_audit.get("prompt_version"),
             "model_loads": source_audit.get("model_loads"),
             "model_calls": source_audit.get("model_calls"),
             "model_wall_seconds": source_audit.get("wall_seconds"),
             "rows": len(rows), "units": len(units),
             "proposals": len(revisions),
             "changed_units": sum(r["changed"] for r in revisions),
             "changed_rows": sum(a["text"] != b["text"] for a, b in zip(source.rows, rows)),
             "windows": window_stats, "revisions": revisions,
             "raw_model_revisions": raw}
    return rows, audit


def publish(source, rows: list[dict], audit: dict, output: Path) -> None:
    if output.exists():
        raise FileExistsError("model-first shadow output already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".l46-staging-", dir=output.parent))
    try:
        (stage / "meeting_readable_transcript.md").write_bytes(source.readable_path.read_bytes())
        candidate = render(rows).replace(
            "# 会议对话稿\n", "# 会议对话稿 · L46 模型优先改写试稿（未经语义核实）\n", 1)
        (stage / "meeting_readable_transcript_model_first.md").write_text(candidate, encoding="utf-8")
        (stage / "model_first.shadow.v1.json").write_text(
            json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        lines = ["# L46 模型直接改写稿逐窗对照", "",
                 "这里只校验来源、JSON、句段 ID、行数、人物与时间；程序不做语义验收。",
                 "此稿仅用于区分模型能力与 L45 词表验收影响，不是正式用户稿。", "",
                 f"- 提议 {audit['proposals']}，改变句段 {audit['changed_units']}，改变人物行 {audit['changed_rows']}。",
                 f"- 模型加载 {audit['model_loads']} 次、调用 {audit['model_calls']} 次、原推理总耗时 {audit['model_wall_seconds']} 秒。",
                 "", "| 窗口 | 句段范围 | 提议 | 实际改动 |", "| --- | --- | ---: | ---: |"]
        for item in audit["windows"]:
            lines.append(f"| {item['index'] + 1} | {item['start']}–{item['end']}"
                         f" | {item['proposed']} | {item['changed']} |")
        lines += ["", "## 模型改动逐句对照", ""]
        for item in audit["revisions"]:
            if not item["changed"]:
                continue
            lines += [f"### {item['turn_id']}", "",
                      "- 原文：" + item["original_text"],
                      "- 模型：" + item["candidate_text"], ""]
        (stage / "comparison_report.md").write_text("\n".join(lines), encoding="utf-8")
        for path in stage.iterdir():
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
        stage.rename(output)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--source-shadow-dir", type=Path)
    parser.add_argument("--source-model-audit", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    source = load_source(args.source_run, args.source_shadow_dir)
    model_audit = json.loads(args.source_model_audit.read_text(encoding="utf-8"))
    rows, audit = project_model_first(source, model_audit, args.source_model_audit)
    publish(source, rows, audit, args.output_dir)
    print(json.dumps({key: audit[key] for key in
                      ("policy_version", "proposals", "changed_units", "changed_rows")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
