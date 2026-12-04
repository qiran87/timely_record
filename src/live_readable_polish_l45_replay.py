"""Revalidate saved L45 model proposals after a guard change, without inference."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import time

from live_readable_polish_l45 import POLICY, _publish, accept_revisions
from live_readable_polish_l45_units import assemble_rows, split_rows
from live_readable_polish_shadow import file_hash, load_source


def replay(source_run: Path, source_shadow_dir: Path, selection_audit: Path,
           output_dir: Path) -> dict:
    started = time.monotonic()
    source = load_source(source_run, source_shadow_dir)
    original = json.loads(selection_audit.read_text(encoding="utf-8"))
    units = split_rows(source.rows)
    if (original.get("source_hashes") != source.hashes
            or original.get("source_run_id") != source.manifest["run_id"]
            or original.get("unit_map") != [
                {"turn_id": u["turn_id"], "source_turn_id": u["source_turn_id"],
                 "source_start": u["source_start"], "source_end": u["source_end"]}
                for u in units]
            or len(original.get("turns", [])) != len(source.rows)
            or any(old["turn_id"] != row["turn_id"] or old["original_text"] != row["text"]
                   for old, row in zip(original["turns"], source.rows))):
        raise ValueError("L45 proposal audit does not match verified source")
    raw = original.get("raw_model_revisions")
    if not isinstance(raw, list):
        raise ValueError("missing raw model proposals")
    accepted_all, rejected_all = [], []
    windows = []
    cursor = 0
    for window in original["windows"]:
        start, end = window["start"], window["end"]
        if not 0 <= start < end <= len(units) or window["status"] != "completed":
            raise ValueError("L45 replay requires completed bounded windows")
        count = window["proposed"]
        proposals = raw[cursor:cursor + count]
        cursor += count
        accepted, rejected = accept_revisions({"revisions": proposals}, units, start, end)
        accepted_all.extend(accepted)
        rejected_all.extend(rejected)
        windows.append({**window, "accepted": len(accepted), "rejected": len(rejected)})
    if cursor != len(raw) or cursor != original["proposed_rows"]:
        raise ValueError("L45 proposal counts do not match")
    candidate_rows = assemble_rows(source.rows, units, accepted_all)
    raw_rows = assemble_rows(source.rows, units, [
        {"turn_id": item["turn_id"], "candidate_text": item["rewritten_text"]}
        for item in raw if isinstance(item, dict)
        and isinstance(item.get("turn_id"), str)
        and isinstance(item.get("rewritten_text"), str)
        and item["rewritten_text"] and "\n" not in item["rewritten_text"]])
    audit = copy.deepcopy(original)
    audit.update(policy_version=POLICY,
                 status="completed" if accepted_all else "completed_no_edits",
                 selection_audit_sha256=file_hash(selection_audit),
                 guard_source_sha256=file_hash(Path(__file__).with_name("live_readable_polish_l45.py")),
                 revalidation_only=True, windows=windows,
                 pre_guard_accepted_revisions=original["accepted_revisions"],
                 accepted_revisions=accepted_all, rejected_revisions=rejected_all,
                 turns=[{**old, "candidate_text": new["text"]}
                        for old, new in zip(original["turns"], candidate_rows)],
                 revalidation_seconds=round(time.monotonic() - started, 3))
    _publish(output_dir, source, candidate_rows, raw_rows, audit)
    return {"policy_version": POLICY, "accepted": len(accepted_all),
            "rejected": len(rejected_all), "revalidation_seconds": audit["revalidation_seconds"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--source-shadow-dir", required=True, type=Path)
    parser.add_argument("--selection-audit", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.source_run, args.source_shadow_dir,
                            args.selection_audit, args.output_dir), ensure_ascii=False))


if __name__ == "__main__":
    main()
