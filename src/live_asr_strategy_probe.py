"""Offline replay of whole speech spans and bounded nearline re-decodes.

This diagnostic never publishes a production journal or writes source audio.
It keeps the VAD spans identical for every model and records every extra
decode, so strategy cost cannot be hidden in a final wall-clock number.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time

import numpy as np

from live_asr_models import MODEL_FILES, OfflineFinalASR
from live_algorithm import bounded_quiet_cut

ROOT = Path(__file__).resolve().parents[1]
FFMPEG = ROOT / "deps_store/host-tools/bin/ffmpeg"
SILERO = ROOT / "model_store/shared/silero-vad/silero_vad.onnx"


def load_pcm(audio: Path) -> np.ndarray:
    completed = subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-i", str(audio),
        "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"],
        capture_output=True, check=True, timeout=120)
    return np.frombuffer(completed.stdout, dtype="<f4").copy()


def _bounded_span(pcm: np.ndarray, start: int, end: int,
                  limit: int) -> list[tuple[int, int]]:
    """Prefer a quiet 200-ms boundary in the last two seconds of a long span."""
    result = []
    while end - start > limit:
        cut = bounded_quiet_cut(pcm[start:end], start, limit)
        result.append((start, cut))
        start = cut
    if end > start:
        result.append((start, end))
    return result


def speech_spans(pcm: np.ndarray, max_seconds: int = 10) -> list[tuple[int, int]]:
    import sherpa_onnx
    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = str(SILERO)
    cfg.silero_vad.threshold = 0.5
    cfg.silero_vad.min_silence_duration = 0.35
    cfg.silero_vad.min_speech_duration = 0.25
    cfg.silero_vad.max_speech_duration = float(max_seconds)
    cfg.sample_rate = 16000
    vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=240)
    spans = []

    def drain():
        while not vad.empty():
            segment = vad.front
            start = int(segment.start)
            end = min(len(pcm), start + len(segment.samples))
            if 0 <= start < end:
                spans.append((start, end))
            vad.pop()

    for start in range(0, len(pcm), 1600):
        vad.accept_waveform(pcm[start:start + 1600])
        drain()
    vad.flush()
    drain()
    bounded = []
    for start, end in spans:
        bounded.extend(_bounded_span(pcm, start, end, max_seconds * 16000))
    return bounded


def pairable(left: dict, right: dict, *, max_gap_ms=800, max_span_ms=20000) -> bool:
    return (0 <= right["start_ms"] - left["end_ms"] <= max_gap_ms and
            right["end_ms"] - left["start_ms"] <= max_span_ms)


def replay(audio: Path, model_id: str, model_dir: Path, *, threads=2,
           span_seconds=10, max_audio_seconds=None, include_rolling=True) -> dict:
    started = time.monotonic()
    pcm = load_pcm(audio)
    if max_audio_seconds is not None:
        pcm = pcm[:int(max_audio_seconds * 16000)]
    spans = speech_spans(pcm, span_seconds)
    load_started = time.monotonic()
    model = OfflineFinalASR(model_id, model_dir, threads=threads, max_seconds=20)
    load_ms = round((time.monotonic() - load_started) * 1000)
    singles = []
    rolling_candidates = []
    try:
        for start, end in spans:
            result = model.decode_result(pcm[start:end])
            singles.append({"start_ms": start // 16, "end_ms": end // 16, **result})
        # A nearline comparison pass: re-decode only a recent adjacent pair.
        # These are candidates, never automatically projected onto two
        # speaker-labelled journal segments without acoustic alignment.
        for left, right in zip(singles, singles[1:]) if include_rolling else ():
            if not pairable(left, right):
                continue
            start, end = left["start_ms"] * 16, right["end_ms"] * 16
            candidate = model.decode_result(pcm[start:end])
            rolling_candidates.append({"start_ms": left["start_ms"], "end_ms": right["end_ms"],
                "source_spans": [[left["start_ms"], left["end_ms"]],
                                 [right["start_ms"], right["end_ms"]]],
                "single_text": left["text"] + right["text"], **candidate})
    finally:
        model.close()
    return {"schema_version": "live.asr_strategy_probe.v1", "experimental": True,
            "audio_sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
            "model_id": model_id, "model_dir": str(model_dir), "threads": threads,
            "audio_ms": len(pcm) // 16, "load_ms": load_ms,
            "wall_ms": round((time.monotonic() - started) * 1000),
            "single_decode_ms": sum(x["decode_ms"] for x in singles),
            "rolling_extra_decode_ms": sum(x["decode_ms"] for x in rolling_candidates),
            "whole_spans": singles, "rolling_candidates": rolling_candidates}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--model", choices=MODEL_FILES, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--span-seconds", type=int, default=10)
    parser.add_argument("--max-audio-seconds", type=int)
    parser.add_argument("--no-rolling", action="store_true")
    args = parser.parse_args()
    if not args.audio.is_file() or args.output_json.exists() or not 1 <= args.span_seconds <= 20:
        parser.error("Input audio/output path/span is invalid")
    report = replay(args.audio, args.model, args.model_dir, threads=args.threads,
                    span_seconds=args.span_seconds, max_audio_seconds=args.max_audio_seconds,
                    include_rolling=not args.no_rolling)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("model_id", "audio_ms", "load_ms", "wall_ms",
        "single_decode_ms", "rolling_extra_decode_ms")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
