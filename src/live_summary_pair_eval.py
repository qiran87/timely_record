"""Offline, source-level comparison of two isolated live-summary experiments.

This deliberately does not turn an ASR transcript or another model's prose
into audio truth. Semantic accuracy requires an independently adjudicated
reference and is reported as not_evaluable here.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import re

try:
    from . import timely_record as core
    from .live_summary_probe import _load_frozen_parent
    from . import live_finalize
except ImportError:  # Direct CLI execution from src/
    import timely_record as core
    from live_summary_probe import _load_frozen_parent
    import live_finalize

SECTIONS = ("abstract", "topics", "decisions", "action_items", "risks", "open_questions")
LOG_RE = re.compile(r"^tool=llama-completion status=(\w+) exit_code=(\d+) elapsed_seconds=([\d.]+)$")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_work(work_dir: Path, source: dict, language: str,
                 ref_map: dict | None = None) -> dict:
    if core.read(work_dir / "transcript.json") != source:
        raise ValueError("Experiment did not use the frozen source transcript")
    minutes = core.read(work_dir / "minutes.json")
    core.validate_minutes(minutes, source, language)
    if ref_map is not None:
        rendered = copy.deepcopy(minutes)
        for key in SECTIONS:
            for item in rendered[key]:
                item["segment_refs"] = [ref_map[sid] for sid in item.pop("segment_ids")]
        if (work_dir / "meeting_minutes.md").read_text(encoding="utf-8") != live_finalize._render_minutes(rendered):
            raise ValueError("Experiment Markdown does not match the verified minutes JSON")
    logs = sorted((work_dir / "logs").glob("summary*.log"))
    calls = []
    for path in logs:
        match = LOG_RE.fullmatch(path.read_text(encoding="utf-8").strip())
        if not match:
            raise ValueError(f"Invalid or incomplete model call log: {path}")
        calls.append({"label": path.stem, "status": match[1], "exit_code": int(match[2]),
                      "elapsed_seconds": float(match[3])})
    if not calls or any(call["status"] != "completed" or call["exit_code"] != 0 for call in calls):
        raise ValueError("Experiment has failed or missing model calls")
    claims = [item for key in SECTIONS for item in minutes[key]]
    refs = [ref for item in claims for ref in item["segment_ids"]]
    # This is a citation *structure* check. A cited sentence may still fail to
    # support a claim, so no semantic precision is inferred from this count.
    return {"minutes_sha256": digest(work_dir / "meeting_minutes.md"),
            "minutes_json_sha256": digest(work_dir / "minutes.json"),
            "claim_count": len(claims),
            "claims_by_section": {key: len(minutes[key]) for key in SECTIONS},
            "valid_citation_count": len(refs),
            "claims_with_valid_citations": sum(bool(item["segment_ids"]) for item in claims),
            "model_call_count": len(calls),
            "model_elapsed_seconds": round(sum(item["elapsed_seconds"] for item in calls), 3),
            "model_calls": calls,
            "semantic_fact_precision": {"status": "not_evaluable", "reason": "no independent audio fact reference"},
            "important_fact_recall": {"status": "not_evaluable", "reason": "no independent audio fact reference"}}


def compare(parent_run: Path, baseline_dir: Path, candidate_dir: Path,
            language: str = "zh", public_output: Path | None = None) -> dict:
    manifest, source, refs = _load_frozen_parent(parent_run)
    baseline = inspect_work(baseline_dir, source, language, refs)
    candidate = inspect_work(candidate_dir, source, language, refs)
    public_hashes = None
    if public_output is not None:
        public_hashes = {name: digest(public_output / name) for name in
                         ("meeting_transcript.md", "meeting_readable_transcript.md")}
    latency_ratio = candidate["model_elapsed_seconds"] / baseline["model_elapsed_seconds"]
    return {"schema_version": "live.summary-pair-eval.experimental.v1",
            "parent_run_id": manifest.get("run_id"),
            "text_input_hash": manifest["text_input_hash"],
            "parent_public_output_hashes": public_hashes,
            "baseline": baseline, "candidate": candidate,
            "call_delta": candidate["model_call_count"] - baseline["model_call_count"],
            "model_elapsed_delta_seconds": round(candidate["model_elapsed_seconds"] - baseline["model_elapsed_seconds"], 3),
            "single_pair_model_elapsed_ratio": round(latency_ratio, 4),
            "single_pair_exceeds_10pct_budget": latency_ratio > 1.1,
            "performance_gate_status": "not_evaluable_without_three_locked_pairs",
            "comparison_decision": "not_evaluable",
            "decision_reason": "One development recording has no independent audio fact reference or frozen holdout policy; source and structural checks do not establish summary quality."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent-live-run", type=Path, required=True)
    parser.add_argument("--baseline-work", type=Path, required=True)
    parser.add_argument("--candidate-work", type=Path, required=True)
    parser.add_argument("--parent-public-output", type=Path)
    parser.add_argument("--language", choices=("zh", "en", "bilingual"), default="zh")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists")
    report = compare(args.parent_live_run, args.baseline_work, args.candidate_work,
                     args.language, args.parent_public_output)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "comparison_decision": report["comparison_decision"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
