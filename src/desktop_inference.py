#!/usr/bin/env python3
"""CPU desktop model adapters; invoked in the isolated conda Python environment.

Each invocation loads one large model, writes one stage artifact, then exits so the
next model can use the same 16 GiB host without keeping prior weights resident.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import types
import wave
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["HF_DATASETS_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["PYANNOTE_METRICS_ENABLED"] = "0"
os.environ.setdefault("OMP_NUM_THREADS", str(min(4, max(1, os.cpu_count() or 1))))


def inference_threads() -> int:
    """Honor the product's thread budget without exceeding local CPU capacity."""
    try:
        requested = int(os.environ["OMP_NUM_THREADS"])
    except (KeyError, ValueError):
        requested = 4
    return min(4, max(1, os.cpu_count() or 1), max(1, requested))


def _guard_optional_japanese_tokenizer():
    """The PC product supports Chinese/English; skip a 38 MB Japanese tokenizer model.

    qwen-asr imports nagisa eagerly even when aligning Chinese or English. Its
    Japanese tokenizer is unused in the product flow and must not add a hidden
    model weight to the otherwise model-free installer. Standalone source runs
    outside the product scope keep the real nagisa dependency.
    """
    if os.environ.get("TIMELY_PRODUCT_LANGUAGE_SCOPE") != "zh_en":
        return
    module = types.ModuleType("nagisa")
    def unsupported_japanese(_text):
        raise RuntimeError("Japanese alignment is not supported by the PC product")
    module.tagging = unsupported_japanese
    sys.modules["nagisa"] = module


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: dict):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def audio_samples(path: Path):
    import numpy as np
    with wave.open(str(path), "rb") as wav:
        if wav.getframerate() != 16000 or wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError("Expected canonical 16 kHz mono PCM16 WAV")
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32) / 32768


def text_language(value: str) -> str:
    chinese = bool(re.search(r"[\u3400-\u9fff]", value))
    english = bool(re.search(r"[A-Za-z]", value))
    return "mixed" if chinese and english else "zh" if chinese else "en" if english else "unknown"


def split_aligned_text(text: str, tokens: list, clip_start: int, clip_end: int,
                       source_chunk: str | None) -> list[dict]:
    """Keep every source word while using aligner times for short speaker-ready spans."""
    positions = []
    cursor = 0
    for token in tokens:
        match = re.search(re.escape(token.text), text[cursor:], flags=re.I)
        if match is None:
            positions = []
            break
        position = cursor + match.start()
        positions.append(position)
        cursor = position + len(token.text)
    cuts = [0]
    if positions:
        for i, token in enumerate(tokens):
            next_position = positions[i + 1] if i + 1 < len(tokens) else len(text)
            separator = text[positions[i] + len(token.text):next_position]
            elapsed = (token.end_time - tokens[cuts[-1]].start_time) * 1000
            pause = tokens[i + 1].start_time - token.end_time if i + 1 < len(tokens) else 0
            if i + 1 == len(tokens) or re.search(r"[。！？.!?；;]", separator) or pause >= 0.55 or elapsed >= 4000 or next_position - positions[cuts[-1]] >= 100:
                cuts.append(i + 1)
    else:
        cuts = [0, len(tokens)]
    entries = []
    for start_index, stop_index in zip(cuts, cuts[1:]):
        selected = tokens[start_index:stop_index]
        char_start = 0 if start_index == 0 else positions[start_index] if positions else 0
        char_stop = positions[stop_index] if positions and stop_index < len(tokens) else len(text)
        value = text[char_start:char_stop].strip()
        start = max(clip_start, clip_start + round(min(t.start_time for t in selected) * 1000))
        end = min(clip_end, clip_start + round(max(t.end_time for t in selected) * 1000))
        if value and end > start:
            entries.append({"start_ms": start, "end_ms": end, "text": value,
                            "language": text_language(value), "source_chunk": source_chunk,
                            "timestamp_source": "forced_aligner" if positions else "forced_aligner_coarse"})
    return entries


def recognize(run: Path, model_dir: Path, max_new_tokens: int = 128):
    _guard_optional_japanese_tokenizer()
    import torch
    from qwen_asr import Qwen3ASRModel

    torch.set_num_threads(inference_threads())

    chunks = read(run / "chunks.json")["chunks"]
    if not chunks:
        save(run / "asr_raw.json", {"schema_version": "1.0", "segments": []})
        return
    model = Qwen3ASRModel.from_pretrained(str(model_dir), dtype=torch.float32,
                                           device_map="cpu", max_inference_batch_size=1,
                                           max_new_tokens=max_new_tokens)
    audio = audio_samples(run / "canonical.wav")
    entries = []
    for chunk in chunks:
        clip = audio[round(chunk["start_ms"] * 16):round(chunk["end_ms"] * 16)]
        result = model.transcribe(audio=(clip, 16000), language=None)[0]
        value = result.text.strip()
        if not value:
            continue
        entries.append({"start_ms": chunk["start_ms"], "end_ms": chunk["end_ms"],
                        "text": value, "detected_language": result.language,
                        "source_chunk": chunk["id"], "timestamp_source": "unaligned_chunk"})
        print(f"qwen_asr {chunk['id']} complete", flush=True)
    if not entries:
        raise RuntimeError("Qwen ASR returned no text for detected speech")
    save(run / "asr_raw.json", {"schema_version": "1.0", "segments": entries})


def align(run: Path, model_dir: Path):
    _guard_optional_japanese_tokenizer()
    import torch
    from qwen_asr import Qwen3ForcedAligner

    torch.set_num_threads(inference_threads())

    raw = read(run / "asr_raw.json")
    if not raw["segments"]:
        save(run / "asr_timed.json", raw)
        return
    model = Qwen3ForcedAligner.from_pretrained(str(model_dir), dtype=torch.float32,
                                                device_map="cpu")
    audio = audio_samples(run / "canonical.wav")
    chunks = {item["id"]: item for item in read(run / "chunks.json")["chunks"]}
    aligned = []
    for entry in raw["segments"]:
        source = chunks.get(entry.get("source_chunk"))
        clip_start = source["start_ms"] if source else entry["start_ms"]
        clip_end = source["end_ms"] if source else entry["end_ms"]
        clip = audio[round(clip_start * 16):round(clip_end * 16)]
        name = entry.get("detected_language") or ("Chinese" if text_language(entry["text"]) in ("zh", "mixed") else "English")
        result = model.align(audio=(clip, 16000), text=entry["text"], language=name)[0]
        tokens = [t for t in result if t.end_time > t.start_time]
        if not tokens:
            raise RuntimeError(f"Forced aligner returned no valid timestamps for {entry['source_chunk']}")
        segments = split_aligned_text(entry["text"], tokens, clip_start, clip_end, entry.get("source_chunk"))
        if not segments:
            raise RuntimeError(f"Forced aligner returned invalid spans for {entry['source_chunk']}")
        aligned.extend(segments)
        print(f"qwen_aligner {entry['source_chunk']} complete", flush=True)
    save(run / "asr_timed.json", {"schema_version": "1.0", "segments": aligned})


def diarize(run: Path, model_dir: Path, num_speakers: int | None):
    import torch
    from pyannote.audio import Pipeline

    torch.set_num_threads(inference_threads())

    if not read(run / "regions.json")["regions"]:
        save(run / "speaker_turns.json", {"schema_version": "1.0", "turns": [],
                                           "speaker_count": 0, "uncertain": False,
                                           "num_speakers_hint": num_speakers})
        return
    pipeline = Pipeline.from_pretrained(str(model_dir))
    kwargs = {"num_speakers": num_speakers} if num_speakers else {}
    output = pipeline(str(run / "canonical.wav"), **kwargs)
    duration = read(run / "input.json")["duration_ms"]
    order = {}
    turns = []
    for turn, speaker in output.speaker_diarization:
        order.setdefault(speaker, len(order) + 1)
        start = max(0, round(turn.start * 1000))
        end = min(duration, round(turn.end * 1000))
        if end > start:
            turns.append({"start_ms": start, "end_ms": end,
                          "speaker_id": f"speaker_{order[speaker]}"})
    save(run / "speaker_turns.json", {"schema_version": "1.0", "turns": turns,
                                       "speaker_count": len(order),
                                       "uncertain": num_speakers is None and len(order) > 8,
                                       "num_speakers_hint": num_speakers})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("asr", "align", "diarize", "live-align-server"))
    parser.add_argument("--run", type=Path)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--num-speakers", type=int)
    parser.add_argument("--max-new-tokens", type=int, default=128)
    args = parser.parse_args()
    if args.stage == 'live-align-server':
        if args.run is not None:
            parser.error('Live align server accepts no run path')
        from live_aligner_server import serve
        return serve(args.model_dir)
    if args.run is None:
        parser.error('--run is required for this stage')
    if args.stage == "asr":
        if not 32 <= args.max_new_tokens <= 512:
            parser.error("--max-new-tokens must be 32..512")
        recognize(args.run, args.model_dir, args.max_new_tokens)
    elif args.stage == "align":
        align(args.run, args.model_dir)
    else:
        diarize(args.run, args.model_dir, args.num_speakers)


if __name__ == "__main__":
    raise SystemExit(main())
