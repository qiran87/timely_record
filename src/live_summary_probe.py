"""A1 summary experiment from confirmed live text, after realtime models exit.

Only text and grammar are written to the selected work directory. This is not
the production live task/output contract and cannot resume lost microphone PCM.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import timely_record as core  # noqa: E402
import live_finalize  # noqa: E402


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _summary_paths(runtime_path: Path | None = None, model_path: Path | None = None) -> dict:
    runtime_path = runtime_path or ROOT / "deps_store/build/llama/bin/llama-completion"
    model_path = model_path or ROOT / "model_store/desktop/summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
    if not runtime_path.is_file() or not model_path.is_file():
        raise FileNotFoundError("Local summary runtime or model is missing")
    return {"summary_runtime": {"path": str(runtime_path)},
            "summary": {"path": str(model_path)}}


def run_summary_probe(report: dict, work_dir: Path, language: str = "zh",
                      prompt_profile: str = "baseline") -> dict:
    if (report.get("schema_version") != "live.probe.v1" or
            report.get("experimental") is not True or
            report.get("status") != "completed" or
            language not in ("zh", "en", "bilingual")):
        raise ValueError("Expected isolated live probe and supported summary language")
    if work_dir.exists() and any(work_dir.iterdir()):
        raise ValueError("Summary experiment work directory must be empty")
    work_dir.mkdir(parents=True, exist_ok=True)
    raw = [s for group in report["groups"] for s in group["segments"] if s["raw_asr_text"].strip()]
    segments = []
    for index, item in enumerate(raw, 1):
        status = item["speaker_status"]
        ids = item["speaker_ids"]
        flags = list(item["flags"])
        if status == "overlap" and len(ids) < 2:
            status, ids = "unknown", []
            flags.append("text_attribution_uncertain")
        segments.append({"id": f"seg_{index:04d}", "start_ms": item["start_ms"],
                         "end_ms": item["end_ms"], "speaker_ids": ids,
                         "speaker_status": status, "language": "mixed",
                         "text": item["raw_asr_text"], "flags": flags})
    transcript = {"schema_version": "1.0", "input_sha256": report["source_audio_sha256"],
                  "duration_ms": report["metrics"]["audio_ms"], "segments": segments}
    core.validate_transcript(transcript)
    core.dump(work_dir / "transcript.json", transcript)
    config = {"summary": "llama_cpp_desktop", "summary_window_chars": 4000,
              "summary_max_tokens": 1200, "summary_global_max_tokens": 1800}
    paths = _summary_paths()
    core.summary_stage(work_dir, config, paths, language, None, None, prompt_profile)
    minutes = core.read(work_dir / "minutes.json")
    if minutes["status"] != "no_speech":
        core.validate_minutes(minutes, transcript, language)
    return {"schema_version": "live.summary-probe.v1", "experimental": True,
            "prompt_profile": prompt_profile,
            "transcript_segments": len(segments), "minutes_status": minutes["status"],
            "claim_count": sum(len(minutes[key]) for key in
                               ("abstract", "topics", "decisions", "action_items", "risks", "open_questions")),
            "work_dir": str(work_dir)}


def _load_frozen_parent(parent_run: Path):
    manifest = core.read(parent_run / "run_manifest.json")
    transcript_path = parent_run / "transcript.json"
    source_path = parent_run / "summary_input.json"
    transcript = core.read(transcript_path)
    source = core.read(source_path)
    digest = manifest.get("text_input_hash")
    if (manifest.get("status") not in ("completed", "completed_with_warnings") or
            not isinstance(digest, str) or digest != transcript.get("text_input_hash") or
            digest != source.get("input_sha256") or source.get("schema_version") != "1.0"):
        raise ValueError("Parent live run is not a matching completed text input")
    for name in ("transcript.json", "minutes.json", "readable_blocks.v2.json"):
        if _sha256(parent_run / name) != manifest.get("artifact_hashes", {}).get(name):
            raise ValueError(f"Parent artifact hash mismatch: {name}")
    actual = transcript.get("segments", [])
    legacy = source.get("segments", [])
    if not actual or len(actual) != len(legacy):
        raise ValueError("Parent source segment count mismatch")
    refs = {}
    for index, (original, item) in enumerate(zip(actual, legacy), 1):
        internal_id = f"seg_{index:04d}"
        if (item.get("id") != internal_id or item.get("text") != original.get("raw_asr_text") or
                item.get("start_ms") != original.get("start_ms") or
                item.get("end_ms") != original.get("end_ms") or
                item.get("speaker_ids") != original.get("speaker_ids") or
                item.get("speaker_status") != original.get("speaker_status")):
            raise ValueError(f"Parent source mismatch at {internal_id}")
        refs[internal_id] = {"session_id": original["session_id"], "segment_id": original["id"]}
    return manifest, source, refs


def _render_shadow_minutes(work_dir: Path, minutes: dict, refs: dict) -> None:
    for key, _ in live_finalize.SECTIONS:
        for claim in minutes.get(key, []):
            claim["segment_refs"] = [refs[item] for item in claim.pop("segment_ids")]
    minutes["source_kind"] = "live_microphone"
    core.dump(work_dir / "minutes_live.json", minutes)
    (work_dir / "meeting_minutes.md").write_text(live_finalize._render_minutes(minutes), encoding="utf-8")


def run_frozen_live_summary(parent_run: Path, work_dir: Path, language: str,
                            prompt_profile: str, runtime_path: Path, model_path: Path,
                            meeting_date: str | None = None, timezone: str | None = None) -> dict:
    """Re-run only the summary from a finalized live task in an isolated directory."""
    if prompt_profile not in ("baseline", "a1") or language not in ("zh", "en", "bilingual"):
        raise ValueError("Unsupported language or prompt profile")
    if work_dir.exists() and any(work_dir.iterdir()):
        raise ValueError("Summary experiment work directory must be empty")
    manifest, source, refs = _load_frozen_parent(parent_run)
    digest = manifest["text_input_hash"]
    paths = _summary_paths(runtime_path, model_path)
    work_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    core.dump(work_dir / "transcript.json", source)
    config = {"summary": "llama_cpp_desktop", "summary_window_chars": 4000,
              "summary_max_tokens": 1200, "summary_global_max_tokens": 1800}
    core.summary_stage(work_dir, config, paths, language, meeting_date, timezone, prompt_profile)
    minutes = core.read(work_dir / "minutes.json")
    core.validate_minutes(minutes, source, language)
    _render_shadow_minutes(work_dir, minutes, refs)
    return {"schema_version": "live.summary-probe.v1", "experimental": True,
            "prompt_profile": prompt_profile, "text_input_hash": digest,
            "summary_runtime_sha256": _sha256(runtime_path), "summary_model_sha256": _sha256(model_path),
            "parent_run_id": manifest.get("run_id"), "parent_asset_identity": "unknown",
            "minutes_sha256": _sha256(work_dir / "meeting_minutes.md"),
            "work_dir": str(work_dir)}


def refilter_frozen_live_summary(parent_run: Path, a1_work_dir: Path,
                                 output_dir: Path, language: str = "zh") -> dict:
    """Compare the shadow filter on identical A1 model output, with no model call."""
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError("Refilter output directory must be empty")
    manifest, source, refs = _load_frozen_parent(parent_run)
    if core.read(a1_work_dir / "transcript.json") != source:
        raise ValueError("A1 work transcript differs from frozen parent")
    minutes = core.read(a1_work_dir / "minutes_pre_filter.json")
    core.validate_minutes(minutes, source, language)
    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    core.filter_unconfirmed_claims_a1b(minutes, source)
    core.filter_fragment_abstracts(minutes, source)
    core.validate_minutes(minutes, source, language)
    core.dump(output_dir / "minutes.json", minutes)
    _render_shadow_minutes(output_dir, minutes, refs)
    return {"schema_version": "live.summary-probe.v1", "experimental": True,
            "prompt_profile": "a1", "filter_profile": "a1b",
            "text_input_hash": manifest["text_input_hash"],
            "minutes_sha256": _sha256(output_dir / "meeting_minutes.md"),
            "output_dir": str(output_dir)}


def main():
    parser = argparse.ArgumentParser(description="Generate experiment minutes from confirmed live text")
    parser.add_argument("report", type=Path, nargs="?")
    parser.add_argument("--frozen-live-run", type=Path)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--language", choices=("zh", "en", "bilingual"), default="zh")
    parser.add_argument("--prompt-profile", choices=("baseline", "a1"), default="baseline")
    parser.add_argument("--summary-runtime", type=Path)
    parser.add_argument("--summary-model", type=Path)
    parser.add_argument("--meeting-date")
    parser.add_argument("--timezone")
    parser.add_argument("--refilter-a1-work", type=Path)
    args = parser.parse_args()
    if args.refilter_a1_work:
        if not args.frozen_live_run or args.report:
            parser.error("--refilter-a1-work requires --frozen-live-run only")
        result = refilter_frozen_live_summary(args.frozen_live_run, args.refilter_a1_work,
                                              args.work_dir, args.language)
        print(json.dumps(result, ensure_ascii=False))
        return
    if bool(args.report) == bool(args.frozen_live_run):
        parser.error("Provide exactly one probe report or --frozen-live-run")
    if args.frozen_live_run:
        if not args.summary_runtime or not args.summary_model:
            parser.error("Frozen live runs require --summary-runtime and --summary-model")
        result = run_frozen_live_summary(args.frozen_live_run, args.work_dir, args.language,
                                         args.prompt_profile, args.summary_runtime, args.summary_model,
                                         args.meeting_date, args.timezone)
    else:
        result = run_summary_probe(json.loads(args.report.read_text(encoding="utf-8")),
                                   args.work_dir, args.language, args.prompt_profile)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
