"""A1 summary experiment from confirmed live text, after realtime models exit.

Only text and grammar are written to the selected work directory. This is not
the production live task/output contract and cannot resume lost microphone PCM.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import timely_record as core  # noqa: E402


def run_summary_probe(report: dict, work_dir: Path, language: str = "zh") -> dict:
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
    paths = {"summary_runtime": {"path": str(ROOT / "deps_store/build/llama/bin/llama-completion")},
             "summary": {"path": str(ROOT / "model_store/desktop/summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf")}}
    if not Path(paths["summary_runtime"]["path"]).is_file() or not Path(paths["summary"]["path"]).is_file():
        raise FileNotFoundError("Local summary runtime or model is missing")
    core.summary_stage(work_dir, config, paths, language, None, None)
    minutes = core.read(work_dir / "minutes.json")
    if minutes["status"] != "no_speech":
        core.validate_minutes(minutes, transcript, language)
    return {"schema_version": "live.summary-probe.v1", "experimental": True,
            "transcript_segments": len(segments), "minutes_status": minutes["status"],
            "claim_count": sum(len(minutes[key]) for key in
                               ("abstract", "topics", "decisions", "action_items", "risks", "open_questions")),
            "work_dir": str(work_dir)}


def main():
    parser = argparse.ArgumentParser(description="Generate experiment minutes from confirmed live text")
    parser.add_argument("report", type=Path)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--language", choices=("zh", "en", "bilingual"), default="zh")
    args = parser.parse_args()
    result = run_summary_probe(json.loads(args.report.read_text(encoding="utf-8")),
                               args.work_dir, args.language)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
