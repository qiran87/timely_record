"""Revalidate an L43 option-selection audit after a safety-rule change, without rerunning Qwen."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import time

from live_readable_polish_l43 import (_candidate, accept_compiled, compile_phase,
                                      publish)
from live_readable_polish_shadow import edit_source_refs, file_hash, load_source


def revalidate_selected(rows: list[dict], windows: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    accepted_all, rejected_all, guarded_windows = [], [], []
    for window in windows:
        start, end = window["start"], window["end"]
        if not 0 <= start < end <= len(rows):
            raise ValueError("selection audit window outside source")
        compiled, rejected = [], []
        for phase_stat in window["phases"]:
            phase = phase_stat["phase"]
            options = phase_stat.get("options", [])
            selected = phase_stat.get("selected_ids", [])
            ids = [option["id"] for option in options]
            if len(ids) != len(set(ids)) or len(selected) != len(set(selected)) or not set(selected) <= set(ids):
                raise ValueError("selection audit option IDs invalid")
            proposals = []
            for option in options:
                if option["id"] in selected:
                    if option["proposal"] != {key: option[key] for key in ("turn_id", "before", "after")}:
                        raise ValueError("selection audit proposal mismatch")
                    proposals.append(option["proposal"])
            edits, errors = compile_phase({"edits": proposals}, rows, start, end, phase)
            compiled.extend(edits)
            rejected.extend(errors)
        accepted, errors = accept_compiled(compiled, rows, start, end)
        rejected.extend(errors)
        accepted_all.extend(accepted)
        rejected_all.extend(rejected)
        guarded_windows.append({"index": window["index"], "start": start, "end": end,
                                "accepted": len(accepted), "rejected": len(rejected)})
    return accepted_all, rejected_all, guarded_windows


def replay(source_run: Path, source_shadow_dir: Path, selection_audit: Path,
           output_dir: Path) -> dict:
    started = time.monotonic()
    source = load_source(source_run, source_shadow_dir)
    original = json.loads(selection_audit.read_text(encoding="utf-8"))
    if (original.get("mode") != "choices" or original.get("source_hashes") != source.hashes
            or original.get("source_run_id") != source.manifest["run_id"]
            or len(original.get("turns", [])) != len(source.rows)
            or any(old["turn_id"] != row["turn_id"] or old["original_text"] != row["text"]
                   for old, row in zip(original["turns"], source.rows))):
        raise ValueError("selection audit does not match verified source")
    accepted, rejected, guarded_windows = revalidate_selected(source.rows, original["windows"])
    candidate_rows = _candidate(source.rows, accepted)
    by_id = {row["turn_id"]: row for row in source.rows}
    enriched = [{**edit, "source_refs": edit_source_refs(by_id[edit["turn_id"]],
                                                        edit["start"], edit["end"])}
                for edit in accepted]
    audit = copy.deepcopy(original)
    audit.update(policy_version="l43_punct_context_word_source_options_guarded_v3",
                 status="completed" if enriched else "completed_no_edits",
                 attempt_id=output_dir.name,
                 selection_audit_sha256=file_hash(selection_audit),
                 guard_source_sha256=file_hash(Path(__file__).with_name("live_readable_polish_l43.py")),
                 revalidation_only=True, selection_windows=original["windows"],
                 windows=guarded_windows,
                 pre_guard_accepted_edits=original["accepted_edits"],
                 accepted_edits=enriched, rejected_edits=rejected,
                 turns=[{**old, "candidate_text": new["text"]}
                        for old, new in zip(original["turns"], candidate_rows)],
                 revalidation_seconds=round(time.monotonic() - started, 3))
    publish(output_dir, source, candidate_rows, audit)
    return {key: audit[key] for key in ("policy_version", "status", "attempt_id", "model_calls",
                                         "wall_seconds", "revalidation_seconds")}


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
