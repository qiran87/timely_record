"""Revalidate a recorded L44 choice run against the current source-only safety rules."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import time

from live_readable_polish_l43 import _candidate
from live_readable_polish_l44 import _publish, accept_surface, surface_options
from live_readable_polish_shadow import (apply_edits, edit_source_refs, file_hash,
                                         load_source)


def _key(option: dict) -> tuple:
    return tuple(option.get(field) for field in
                 ("kind", "turn_id", "start", "end", "before", "after", "deleted_unit", "lead_in"))


def revalidate_choices(rows: list[dict], original: dict) -> tuple[list[dict], list[dict], list[dict]]:
    selected_edits, dropped, windows = [], [], []
    seed_edits = original["seed_edits"]
    for old_window in original["windows"]:
        if old_window["status"] not in ("completed", "no_candidate"):
            windows.append({"index": old_window["index"], "status": old_window["status"], "accepted": 0})
            continue
        start, end = old_window["start"], old_window["end"]
        options = surface_options(rows, start, end)
        current_by_key = {_key(option): option for option in options}
        old_by_id = {option["id"]: option for option in old_window["options"]}
        if len(old_by_id) != len(old_window["options"]):
            raise ValueError("duplicate original option IDs")
        selected_ids = []
        for old_id in old_window.get("selected_ids", []):
            old = old_by_id.get(old_id)
            if old is None:
                raise ValueError("selected ID missing from original audit")
            current = current_by_key.get(_key(old))
            if current is None:
                dropped.append({"turn_id": old["turn_id"], "old_id": old_id,
                                "kind": old["kind"], "before": old["before"],
                                "reason": "no_longer_allowed_by_guard"})
            else:
                selected_ids.append(current["id"])
        accepted, rejected = accept_surface(rows, start, end, options, selected_ids, seed_edits)
        for edit in accepted:
            # Preserve the original rule/model decision provenance by stable content.
            old_match = next(old for old in old_window["options"]
                             if _key(old) == _key(next(opt for opt in options
                                                        if opt["id"] == edit["option_id"])))
            edit["decision_source"] = ("literal_rule" if old_match["id"]
                                       in old_window.get("literal_rule_ids", []) else "qwen_choice")
        selected_edits.extend(accepted)
        dropped.extend(rejected)
        windows.append({"index": old_window["index"], "start": start, "end": end,
                        "status": "completed", "accepted": len(accepted),
                        "dropped": len(rejected)})
    return selected_edits, dropped, windows


def replay(source_run: Path, source_shadow_dir: Path, selection_audit: Path,
           output_dir: Path) -> dict:
    started = time.monotonic()
    source = load_source(source_run, source_shadow_dir)
    original = json.loads(selection_audit.read_text(encoding="utf-8"))
    if (original.get("source_hashes") != source.hashes
            or original.get("source_run_id") != source.manifest["run_id"]
            or len(original.get("turns", [])) != len(source.rows)
            or any(old["turn_id"] != row["turn_id"] or old["original_text"] != row["text"]
                   for old, row in zip(original["turns"], source.rows))):
        raise ValueError("L44 audit does not match source")
    seed = original["seed_edits"]
    if any(len(edit["before"]) != len(edit["after"]) for edit in seed):
        raise ValueError("seed edits changed source offsets")
    rows = _candidate(source.rows, seed)
    selected, dropped, windows = revalidate_choices(rows, original)
    candidate_rows = apply_edits(source.rows, seed + selected)
    by_id = {row["turn_id"]: row for row in source.rows}
    enriched = [{**edit, "source_refs": edit_source_refs(by_id[edit["turn_id"]],
                                                        edit["start"], edit["end"])}
                for edit in selected]
    audit = copy.deepcopy(original)
    audit.update(policy_version="l44_surface_choices_plus_literal_rules_guarded_v3",
                 status="completed", revalidation_only=True,
                 selection_audit_sha256=file_hash(selection_audit),
                 guard_source_sha256=file_hash(Path(__file__).with_name("live_readable_polish_l44.py")),
                 selection_windows=original["windows"], windows=windows,
                 pre_guard_accepted_edits=original["accepted_edits"],
                 accepted_edits=enriched, rejected_edits=dropped,
                 turns=[{**old, "candidate_text": new["text"]}
                        for old, new in zip(original["turns"], candidate_rows)],
                 revalidation_seconds=round(time.monotonic() - started, 3))
    _publish(output_dir, source, candidate_rows, audit)
    return {"policy_version": audit["policy_version"], "accepted": len(enriched),
            "dropped": len(dropped), "model_calls_original": audit["model_calls"]}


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
