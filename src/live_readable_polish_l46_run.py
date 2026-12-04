"""Run one model-led rewrite request per window, with no semantic post-filter."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from live_readable_polish_l45_units import split_rows
from live_readable_polish_l46_model import PROMPT_VERSION, propose_window
from live_readable_polish_l46_model_first import (project_model_first, publish,
                                                  validate_window_proposals)
from live_readable_polish_model import local_server
from live_readable_polish_shadow import (MODEL_SHA256, context_rows, file_hash,
                                         load_source, plan_windows)


def run(args) -> dict:
    started = time.monotonic()
    source = load_source(args.source_run, args.source_shadow_dir)
    if file_hash(args.model) != MODEL_SHA256:
        raise ValueError("Qwen3-4B model hash mismatch")
    units = split_rows(source.rows)
    windows = plan_windows(units)
    raw, stats = [], []
    with local_server(args.server, args.model) as server:
        startup_seconds = server.startup_seconds
        for index, (start, end) in enumerate(windows):
            if time.monotonic() - started >= args.task_budget:
                raise TimeoutError("L46 task budget exhausted before complete meeting")
            left = context_rows(units, start, -1)
            right = context_rows(units, end, 1)
            by_id = {item["turn_id"]: item["rewritten_text"] for item in raw}
            accepted_rows = [{**unit, "text": by_id.get(unit["turn_id"], unit["text"])}
                             for unit in units]
            remaining = max(1, int(args.task_budget - (time.monotonic() - started)))
            response, timing = propose_window(
                server, units, accepted_rows, start, end, left, right,
                timeout=min(args.window_timeout, remaining))
            validate_window_proposals(response["revisions"], units, start, end)
            raw.extend(response["revisions"])
            stats.append({"index": index, "start": start, "end": end,
                          "status": "completed", "target_chars": sum(len(u["text"]) for u in units[start:end]),
                          "proposed": len(response["revisions"]), **timing})
            print(json.dumps({"window": index + 1, "of": len(windows),
                              "proposed": len(response["revisions"]),
                              "model_seconds": timing["model_seconds"]}, ensure_ascii=False), flush=True)
    model_audit = {"source_run_id": source.manifest["run_id"],
                   "source_hashes": source.hashes,
                   "unit_map": [{"turn_id": u["turn_id"], "source_turn_id": u["source_turn_id"],
                                 "source_start": u["source_start"], "source_end": u["source_end"]}
                                for u in units],
                   "sentence_units": len(units),
                   "turns": [{"turn_id": r["turn_id"], "original_text": r["text"]}
                             for r in source.rows],
                   "windows": stats, "raw_model_revisions": raw,
                   "proposed_rows": len(raw), "model_sha256": MODEL_SHA256,
                   "runner_sha256": file_hash(args.server),
                   "prompt_version": PROMPT_VERSION,
                   "model_loads": 1, "model_calls": len(stats),
                   "model_startup_seconds": startup_seconds,
                   "model_peak_rss_bytes": server.peak_child_rss_bytes,
                   "wall_seconds": round(time.monotonic() - started, 3)}
    rows, audit = project_model_first(source, model_audit)
    audit["runner_sha256"] = model_audit["runner_sha256"]
    audit["model_startup_seconds"] = startup_seconds
    audit["model_peak_rss_bytes"] = model_audit["model_peak_rss_bytes"]
    publish(source, rows, audit, args.output_dir)
    return {key: audit[key] for key in ("policy_version", "model_calls",
                                        "proposals", "changed_units", "changed_rows",
                                        "model_wall_seconds")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--source-shadow-dir", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--window-timeout", type=int, default=180)
    parser.add_argument("--task-budget", type=int, default=1200)
    args = parser.parse_args()
    print(json.dumps(run(args), ensure_ascii=False))


if __name__ == "__main__":
    main()
