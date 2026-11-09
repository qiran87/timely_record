#!/usr/bin/env python3
"""Build a source-only model view from already downloaded, verified local files.

This never downloads or copies model weights. It is not a release catalog.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BINDING = ROOT / "config/asset_binding.v1.json"
EXPERIMENTS = ROOT / "config/pc_mvp_model_experiments.v1.json"
TARGET = ROOT / ".dev_model_pack/pc-offline/dev-v1"
ALIGNER = ROOT / "model_store/desktop/aligner-qwen3-0.6b"
ASR = ROOT / "model_store/mobile/asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"

SOURCES = {
    "silero-vad-onnx": ROOT / "model_store/shared/silero-vad/silero_vad.onnx",
    "sensevoice-model": ASR / "model.int8.onnx",
    "sensevoice-tokens": ASR / "tokens.txt",
    "aligner-model": ALIGNER / "model.safetensors",
    "aligner-config": ALIGNER / "config.json",
    "aligner-generation": ALIGNER / "generation_config.json",
    "aligner-tokenizer-config": ALIGNER / "tokenizer_config.json",
    "aligner-vocab": ALIGNER / "vocab.json",
    "aligner-merges": ALIGNER / "merges.txt",
    "aligner-preprocessor": ALIGNER / "preprocessor_config.json",
    "aligner-chat-template": ALIGNER / "chat_template.json",
    "nemotron-q8": ROOT / "model_store/desktop/speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf",
    "qwen4-summary": ROOT / "model_store/desktop/summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    binding = json.loads(BINDING.read_text())
    required = [asset_id for item in binding["logical_assets"] for asset_id in item["required_asset_ids"]]
    if len(required) != len(set(required)) or set(required) != set(SOURCES):
        print("MODEL_BINDING_MISMATCH: source map differs from binding", file=sys.stderr)
        return 2
    missing = [asset_id for asset_id in required if not SOURCES[asset_id].is_file()]
    if missing:
        print("DEV_MODEL_ASSET_MISSING: " + ", ".join(missing), file=sys.stderr)
        return 2
    experiments = json.loads(EXPERIMENTS.read_text())
    anchored = {str(ROOT / file["path"]): file for asset in experiments["assets"].values()
                for file in asset.get("files", [])}
    files = []
    for item in binding["logical_assets"]:
        for asset_id in item["required_asset_ids"]:
            source = SOURCES[asset_id]
            relative = item["relative_path"] if item["kind"] == "file" else item["relative_path"] + "/" + source.name
            size = source.stat().st_size
            actual_hash = sha256(source)
            anchor = anchored.get(str(source))
            if anchor and (size != anchor["bytes"] or actual_hash != anchor["sha256"]):
                print(f"DEV_MODEL_ASSET_HASH_MISMATCH: {asset_id}", file=sys.stderr)
                return 2
            files.append({"asset_id": asset_id, "relative_path": relative, "bytes": size, "sha256": actual_hash})
    manifest = {"schema_version": "asset_manifest.v1", "pack_id": binding["pack_id"],
                "pack_version": "dev-v1", "config_id": binding["config_id"],
                "asset_binding_sha256": sha256(BINDING), "files": files}
    if TARGET.exists():
        existing = TARGET / "asset_manifest.v1.json"
        if existing.is_file() and json.loads(existing.read_text()) == manifest:
            print(json.dumps({"status": "unchanged", "model_root": str(TARGET),
                              "asset_manifest_sha256": sha256(existing)}))
            return 0
        print("DEV_MODEL_VIEW_CONFLICT: existing view differs; inspect before replacing", file=sys.stderr)
        return 2
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    temporary = TARGET.parent / (".dev-v1.tmp-" + uuid.uuid4().hex)
    try:
        temporary.mkdir()
        for file in files:
            target = temporary / file["relative_path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(SOURCES[file["asset_id"]])
        manifest_path = temporary / "asset_manifest.v1.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        temporary.rename(TARGET)
        print(json.dumps({"status": "created", "model_root": str(TARGET),
                          "asset_manifest_sha256": sha256(TARGET / "asset_manifest.v1.json")}))
        return 0
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


if __name__ == "__main__":
    raise SystemExit(main())
