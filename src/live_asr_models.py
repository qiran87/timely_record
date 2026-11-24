"""Offline, local ASR candidates for live final-text experiments.

The model directory is supplied by the caller. Importing this module never
downloads weights, and decoding never writes microphone PCM to disk.
"""
from __future__ import annotations

from pathlib import Path
import hashlib
import json
import sys
import time

import numpy as np


MODEL_FILES = {
    "sensevoice-int8": ("model.int8.onnx", "tokens.txt"),
    "firered-ctc-int8": ("model.int8.onnx", "tokens.txt"),
    "firered-aed-int8": ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt"),
    "qwen3-asr-0.6b-int8": ("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx",
                           "tokenizer/tokenizer_config.json", "tokenizer/vocab.json",
                           "tokenizer/merges.txt"),
}


class LocalASRError(RuntimeError):
    pass


def verify_candidate_assets(model_id: str, model_dir: Path) -> str:
    """Verify a local ASR asset against the source or frozen engine lock."""
    lock_root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    lock_path = lock_root / "config/live_final_asr_candidates.v1.json"
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        spec = lock["models"][model_id]
        if lock["schema_version"] != "live.final_asr_candidates.v1":
            raise ValueError("Unsupported candidate lock")
        model_dir = Path(model_dir)
        if model_dir.is_symlink() or not model_dir.is_dir():
            raise ValueError("Model directory is missing or a symlink")
        for item in spec["files"]:
            path = model_dir / item["path"]
            if path.is_symlink() or not path.is_file() or path.stat().st_size != item["bytes"]:
                raise ValueError(f"Model asset mismatch: {item['path']}")
            digest = hashlib.sha256()
            with path.open("rb") as source:
                while block := source.read(4 * 1024 * 1024):
                    digest.update(block)
            if digest.hexdigest() != item["sha256"]:
                raise ValueError(f"Model asset hash mismatch: {item['path']}")
        return hashlib.sha256(lock_path.read_bytes()).hexdigest()
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise LocalASRError(str(error)) from error


class OfflineFinalASR:
    """One loaded recognizer; one call decodes one bounded 16-kHz mono range."""

    def __init__(self, model_id: str, model_dir: Path, *, threads: int = 2,
                 max_seconds: float = 20):
        if model_id not in MODEL_FILES or not 1 <= threads <= 16 or not 0 < max_seconds <= 30:
            raise LocalASRError("Invalid final ASR configuration")
        model_dir = Path(model_dir)
        if not model_dir.is_dir() or any(not (model_dir / name).is_file()
                                         for name in MODEL_FILES[model_id]):
            raise LocalASRError(f"Missing {model_id} model assets in {model_dir}")
        import sherpa_onnx
        self.model_id = model_id
        self.max_samples = int(max_seconds * 16000)
        common = dict(num_threads=threads, provider="cpu")
        if model_id == "sensevoice-int8":
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model_dir / "model.int8.onnx"),
                tokens=str(model_dir / "tokens.txt"), use_itn=True,
                sample_rate=16000, **common)
        elif model_id == "firered-ctc-int8":
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_fire_red_asr_ctc(
                model=str(model_dir / "model.int8.onnx"),
                tokens=str(model_dir / "tokens.txt"), **common)
        elif model_id == "firered-aed-int8":
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_fire_red_asr(
                encoder=str(model_dir / "encoder.int8.onnx"),
                decoder=str(model_dir / "decoder.int8.onnx"),
                tokens=str(model_dir / "tokens.txt"), **common)
        else:
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
                conv_frontend=str(model_dir / "conv_frontend.onnx"),
                encoder=str(model_dir / "encoder.int8.onnx"),
                decoder=str(model_dir / "decoder.int8.onnx"),
                tokenizer=str(model_dir / "tokenizer"), sample_rate=16000,
                max_new_tokens=256, **common)

    def decode_result(self, samples) -> dict:
        pcm = np.ascontiguousarray(samples, dtype=np.float32)
        if pcm.ndim != 1 or not 0 < len(pcm) <= self.max_samples or not np.isfinite(pcm).all():
            raise LocalASRError("Final ASR audio must be finite, mono and within the model limit")
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, pcm)
        started = time.monotonic()
        self.recognizer.decode_stream(stream)
        elapsed_ms = round((time.monotonic() - started) * 1000)
        result = stream.result
        return {"text": result.text.strip(), "decode_ms": elapsed_ms,
                "audio_ms": round(len(pcm) / 16),
                "timestamps": list(result.timestamps) if result.timestamps else []}

    def decode(self, samples) -> str:
        return self.decode_result(samples)["text"]

    def close(self):
        self.recognizer = None
