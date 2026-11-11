"""Versioned local product run entry. The standalone CLI remains independent."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import UUID


def execute(core, request_file: str, runtime: dict) -> int:
    Error = core.DemoError
    request_path = Path(request_file)
    if not request_path.is_absolute() or not request_path.is_file():
        raise Error("RUN_REQUEST_INVALID", "Request must be an existing absolute file")
    try:
        req = core.read(request_path)
    except (OSError, ValueError) as exc:
        raise Error("RUN_REQUEST_INVALID", "Request JSON is invalid") from exc
    if not isinstance(req, dict) or req.get("schema_version") != "run.request.v1":
        raise Error("RUN_REQUEST_INVALID", "Unsupported request schema")
    for key in ("job_id", "run_id", "attempt_id", "model_installation_id"):
        try:
            if str(UUID(req[key])) != req[key]:
                raise ValueError()
        except (KeyError, TypeError, ValueError) as exc:
            raise Error("RUN_REQUEST_INVALID", f"Invalid {key}") from exc
    for key in ("input_path", "model_root", "work_root", "output_dir"):
        if not isinstance(req.get(key), str) or not Path(req[key]).is_absolute():
            raise Error("RUN_REQUEST_INVALID", f"Invalid {key}")
    for key in ("asset_manifest_sha256", "asset_binding_sha256"):
        if not re.fullmatch(r"[a-f0-9]{64}", req.get(key, "")):
            raise Error("RUN_REQUEST_INVALID", f"Invalid {key}")
        if req[key] != runtime.get(key):
            raise Error("MODEL_BINDING_MISMATCH", f"Runtime {key} differs")
    for key in ("model_root", "pack_id", "pack_version"):
        if req[key] != runtime.get(key):
            raise Error("MODEL_BINDING_MISMATCH", f"Runtime {key} differs")
    if req.get("summary_lang") not in ("zh", "en", "bilingual"):
        raise Error("RUN_REQUEST_INVALID", "Invalid summary language")
    if req.get("meeting_date") is not None:
        try:
            date.fromisoformat(req["meeting_date"])
        except (TypeError, ValueError) as exc:
            raise Error("RUN_REQUEST_INVALID", "Invalid meeting date") from exc
    if req.get("timezone") is not None and (not isinstance(req["timezone"], str) or len(req["timezone"]) > 80):
        raise Error("RUN_REQUEST_INVALID", "Invalid timezone")
    if req.get("resume_run_id") not in (None, req["run_id"]):
        raise Error("RUN_REQUEST_INVALID", "Resume run identity differs")
    run = Path(req["work_root"])
    out = Path(req["output_dir"])
    inp = Path(req["input_path"])
    if run.name != req["run_id"] or out.name != req["run_id"] or run.parent.name != req["job_id"] or out.parent.name != req["job_id"]:
        raise Error("RUN_REQUEST_INVALID", "Run paths do not match job/run identity")
    if not inp.is_file() or inp.is_symlink():
        raise Error("INPUT_INVALID", "Managed input is missing or is a link")
    runtime_root = Path(runtime["runtime_root"])
    config_lock = core.LOCK if runtime["mode"] == "source" else runtime_root / "config/models.lock.json"
    provenance_root = core.ROOT / "src" if runtime["mode"] == "source" else runtime_root / "config/source-provenance"
    orchestrator_hash = core.digest(provenance_root / "timely_record.py")
    renderer_hash = core.digest(provenance_root / "readable_transcript.py")
    cfg = core.read(config_lock)["configs"].get(req.get("config_id"))
    if not cfg or cfg.get("pipeline") != "desktop" or cfg.get("diarization") != "nemotron3":
        raise Error("CONFIG_INVALID", "Unsupported product configuration")
    binding_root = Path(runtime["runtime_root"])
    binding = core.read(binding_root / ("config/asset_binding.v1.json" if runtime["mode"] == "source" else "asset_binding.v1.json"))
    if binding["config_id"] != req["config_id"]:
        raise Error("MODEL_BINDING_MISMATCH", "Configuration differs")
    preflight = core.product_preflight_json(runtime)
    if not preflight["ready"]:
        raise Error(preflight["reason_code"] or "MODEL_NOT_READY", "Model or runtime is not ready")
    model_root = Path(req["model_root"])
    assets = {}
    for logical in binding["logical_assets"]:
        key = logical["key"]
        relative = logical["relative_path"]
        if key == "aligner_snapshot":
            assets["aligner"] = {"path": str(core.safe_asset_path(model_root, relative + "/model.safetensors", runtime["mode"] == "source"))}
        else:
            assets[key] = {"path": str(core.safe_asset_path(model_root, relative, runtime["mode"] == "source"))}
    for key, field in (("desktop_python", "desktop_worker_command"), ("speaker_runtime", "speaker_runner_command"),
                       ("summary_runtime", "llama_path")):
        command = runtime[field]
        assets[key] = {"path": command[0] if isinstance(command, list) else command}
    assets["desktop_worker"] = {"path": runtime["desktop_worker_command"][1] if len(runtime["desktop_worker_command"]) > 1 else ""}
    core.ff = lambda name: Path(runtime[f"{name}_path"])
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["TIMELY_PRODUCT_LANGUAGE_SCOPE"] = "zh_en"
    os.environ["OMP_NUM_THREADS"] = str(core.inference_threads())
    operations = {
        "input": lambda: core.normalize(inp, run),
        "vad": lambda: core.vad_stage(run, assets),
        "asr": lambda: core.asr_stage(run, cfg, assets),
        "timestamp_alignment": lambda: core.timed_stage(run, cfg, assets),
        "diarization": lambda: core.diarization_stage(run, cfg, assets, None),
        "alignment": lambda: core.alignment_stage(run),
        "summary": lambda: core.summary_stage(run, cfg, assets, req["summary_lang"], req.get("meeting_date"), req.get("timezone")),
    }
    manifest_path = run / "run_manifest.json"
    if req["resume_run_id"] is None:
        if out.exists() or (run.exists() and any(item.name not in
            ("cancel.request.v1.json", "suspend.request.v1.json") for item in run.iterdir())):
            raise Error("RUN_EXISTS", "Run or output already exists")
        run.mkdir(parents=True, exist_ok=True)
        manifest = {
            "schema_version": "2.0", "output_contract_version": 2,
            "job_id": req["job_id"], "run_id": req["run_id"], "attempt_id": req["attempt_id"],
            "pipeline": "desktop", "target": "host", "input": str(inp), "input_sha256": core.digest(inp),
            "model_root": str(model_root), "model_installation_id": req["model_installation_id"],
            "pack_id": req["pack_id"], "pack_version": req["pack_version"],
            "asset_manifest_sha256": req["asset_manifest_sha256"],
            "asset_binding_sha256": req["asset_binding_sha256"],
            "engine_manifest_sha256": runtime["engine_manifest_sha256"],
            "config_id": req["config_id"], "config_snapshot": cfg,
            "orchestrator_sha256": orchestrator_hash,
            "readable_renderer_sha256": renderer_hash,
            "output_dir": str(out), "summary_lang": req["summary_lang"],
            "meeting_date": req.get("meeting_date"), "timezone": req.get("timezone"),
            "status": "preflight", "stages": {stage: "pending" for stage in core.STAGES},
            "artifact_hashes": {}, "manifest_revision": 0,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
    else:
        if not manifest_path.is_file():
            raise Error("RESUME_MISMATCH", "Run manifest is missing")
        manifest = core.read(manifest_path)
        expected = {"schema_version": "2.0", "job_id": req["job_id"], "run_id": req["run_id"],
                    "input_sha256": core.digest(inp), "model_installation_id": req["model_installation_id"],
                    "asset_manifest_sha256": req["asset_manifest_sha256"], "asset_binding_sha256": req["asset_binding_sha256"],
                    "engine_manifest_sha256": runtime["engine_manifest_sha256"], "config_id": req["config_id"],
                    "orchestrator_sha256": orchestrator_hash}
        if any(manifest.get(key) != value for key, value in expected.items()):
            raise Error("RESUME_MISMATCH", "Input, runtime, or model changed")
        for stage in core.STAGES[:-1]:
            if manifest["stages"][stage] == "completed":
                hashes = manifest.get("stage_artifact_hashes", {}).get(stage, {})
                if set(hashes) != set(core.ARTIFACTS[stage]) or any(core.digest(run / name) != sha for name, sha in hashes.items()):
                    raise Error("RESUME_MISMATCH", f"Committed stage changed: {stage}")
        manifest["attempt_id"] = req["attempt_id"]
    seq = 0

    def save():
        manifest["manifest_revision"] += 1
        core.dump(manifest_path, manifest)

    def emit(stage, state):
        nonlocal seq
        seq += 1
        print(json.dumps({"schema_version": "run.event.v1", "job_id": req["job_id"],
                          "run_id": req["run_id"], "attempt_id": req["attempt_id"], "seq": seq,
                          "time": datetime.now(timezone.utc).isoformat(), "stage": stage,
                          "state": state, "manifest_revision": manifest["manifest_revision"]},
                         separators=(",", ":")), flush=True)

    def stop_requested():
        for name, status, code in (("cancel.request.v1.json", "cancelled", 130),
                                   ("suspend.request.v1.json", "interrupted", 75)):
            path = run / name
            if path.is_file():
                signal = core.read(path)
                if signal.get("job_id") == req["job_id"] and signal.get("run_id") == req["run_id"]:
                    manifest["status"] = status
                    manifest["stop_reason"] = signal.get("reason", status)
                    save(); emit("run", status)
                    return code
        return None

    try:
        manifest["status"] = "running"; save(); emit("run", "running")
        for stage, func in operations.items():
            if manifest["stages"][stage] == "completed":
                continue
            stopped = stop_requested()
            if stopped is not None:
                return stopped
            manifest["stages"][stage] = "running"; save(); emit(stage, "running")
            started = time.monotonic()
            func()
            hashes = {name: core.digest(run / name) for name in core.ARTIFACTS[stage]}
            manifest.setdefault("stage_artifact_hashes", {})[stage] = hashes
            manifest["artifact_hashes"].update(hashes)
            manifest["stages"][stage] = "completed"
            manifest.setdefault("stage_seconds", {})[stage] = round(time.monotonic() - started, 3)
            save(); emit(stage, "completed")
        stopped = stop_requested()
        if stopped is not None:
            return stopped
        if manifest["stages"]["export"] != "completed":
            manifest["output_hashes"] = core.export(run, out, manifest)
            readable = run / "readable_blocks.v1.json"
            manifest["artifact_hashes"][readable.name] = core.digest(readable)
            manifest["stages"]["export"] = "completed"; save(); emit("export", "completed")
        transcript = core.read(run / "transcript.json")
        minutes = core.read(run / "minutes.json")
        manifest["status"] = ("completed_no_speech" if not transcript["segments"] else
                              "completed_with_warnings" if minutes.get("filter_warnings") or minutes.get("merge_warnings") or
                              any(s["speaker_status"] == "unknown" or "timestamp_approximate" in s["flags"] for s in transcript["segments"])
                              else "completed")
        manifest["finished_at"] = datetime.now(timezone.utc).isoformat()
        save(); emit("run", manifest["status"])
        return 0
    except Exception as exc:
        manifest["status"] = "failed"
        manifest["error"] = {"code": exc.code if isinstance(exc, Error) else "UNEXPECTED"}
        save(); emit("run", "failed")
        raise
