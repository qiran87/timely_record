"""Opt-in, offline VibeVoice streaming candidate and paired transcript evidence.

This source-mode experiment never changes the product live-session contract.
The Microsoft implementation is supplied explicitly as a dependency, and its
checkpoint geometry controls every window. Audio is fed incrementally to the
same KV state; the file command is a reproducible replay of that interface.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import sys
import time

import numpy as np

try:
    import resource
except ImportError:  # Windows candidate source mode
    resource = None


SPEAKER = re.compile(r"Speaker\s+(\d+)\s*:")


def peak_rss_bytes():
    if resource is None:
        return None
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


@dataclass(frozen=True)
class Geometry:
    rate: int
    advance: int
    lookahead: int

    @property
    def window(self) -> int:
        return self.advance + self.lookahead

    @classmethod
    def from_checkpoint(cls, model_dir: Path) -> "Geometry":
        if not model_dir.is_dir() or not (model_dir / "model.safetensors.index.json").is_file():
            raise ValueError("MODEL_NOT_READY: local streaming checkpoint is incomplete")
        cfg = json.loads((model_dir / "preprocessor_config.json").read_text())
        index = json.loads((model_dir / "model.safetensors.index.json").read_text())
        shards = set(index.get("weight_map", {}).values())
        if not shards or any(not (model_dir / shard).is_file() or
                             (model_dir / shard).stat().st_size == 0 for shard in shards):
            raise ValueError("MODEL_NOT_READY: checkpoint shard is missing")
        required = ("target_sample_rate", "speech_tok_compress_ratio", "chunk_frames", "lookahead_frames")
        if any(k not in cfg or not isinstance(cfg[k], int) or cfg[k] <= 0 for k in required):
            raise ValueError("MODEL_NOT_READY: streaming geometry is invalid")
        return cls(cfg["target_sample_rate"],
                   cfg["speech_tok_compress_ratio"] * cfg["chunk_frames"],
                   cfg["speech_tok_compress_ratio"] * cfg["lookahead_frames"])


def parse_chunk(text: str, previous: str | None) -> tuple[list[dict], str | None, list[str]]:
    """Preserve every text character and mark missing/multiple speaker tags."""
    flags = []
    matches = list(SPEAKER.finditer(text))
    if not matches and text.strip():
        flags.append("speaker_carried" if previous else "speaker_unknown")
    if len(matches) > 1:
        flags.append("multiple_speakers_in_chunk")
    spans = []
    speaker = previous
    cursor = 0
    for match in matches:
        prefix = text[cursor:match.start()]
        if prefix.strip():
            spans.append({"speaker": speaker, "text": prefix})
        speaker = f"speaker_{int(match.group(1)) + 1}"
        cursor = match.end()
    tail = text[cursor:]
    if tail.strip():
        spans.append({"speaker": speaker, "text": tail})
    if len({span["speaker"] for span in spans}) > 1 and "multiple_speakers_in_chunk" not in flags:
        flags.append("multiple_speakers_in_chunk")
    if not spans and text.strip():
        flags.append("unparsed_text")
    return spans, speaker, flags


def render(chunks: list[dict], output: Path, title: str, *, quantization: str = "none",
           compute_dtype: str = "float32") -> None:
    display_dtype = "BF16" if compute_dtype == "bfloat16" else "FP32"
    condition = ("CPU 动态 INT8 量化" if quantization == "dynamic_int8"
                 else f"未量化 {display_dtype}")
    lines = [f"# {title}", "", f"运行条件：{condition}。",
             "未对齐处显示模型负责的粗块窗口；有字词声学对齐处显示字词时间。", ""]
    for chunk in chunks:
        display_spans = []
        for span in chunk["spans"]:
            if (display_spans and "sample_start" in span and
                    "sample_end" in display_spans[-1] and
                    span["speaker"] == display_spans[-1]["speaker"] and
                    span.get("status") == display_spans[-1].get("status") and
                    0 <= span["sample_start"] - display_spans[-1]["sample_end"] <= 400 * 16):
                display_spans[-1]["text"] += span["text"]
                display_spans[-1]["sample_end"] = span["sample_end"]
            else:
                display_spans.append(span.copy())
        for span in display_spans:
            body = span["text"].strip()
            if body:
                a, b = chunk["target_seconds"]
                if "sample_start" in span:
                    a, b = span["sample_start"] / 16000, span["sample_end"] / 16000
                label = span["speaker"] or "说话人待核对"
                if span.get("status") == "overlap":
                    label += " · 含多人重叠"
                lines.append(f"- [{a:.2f}~{b:.2f}s] {label}：{body}")
    output.write_text("\n".join(lines) + "\n")


class VibeVoiceStream:
    def __init__(self, model, tokenizer, geometry: Geometry, *, context_info: str | None = None,
                 max_tokens: int = 256):
        self.model = model
        self.tokenizer = tokenizer
        self.geometry = geometry
        import torch
        with torch.inference_mode():
            self.state = model.init_streaming_state(tokenizer, context_info=context_info)
        self.max_tokens = max_tokens
        self.buffer = np.zeros(0, dtype=np.float32)
        self.received = 0
        self.index = 0
        self.previous_speaker = None
        self.finished = False

    def _decode(self, window: np.ndarray) -> dict:
        import torch
        start = self.index * self.geometry.advance
        entered = time.monotonic()
        class TokenCounter:
            def __init__(self, tokenizer):
                self.tokenizer = tokenizer
                self.count = 0

            def decode(self, tokens, **kwargs):
                self.count = len(tokens)
                return self.tokenizer.decode(tokens, **kwargs)

            def __getattr__(self, name):
                return getattr(self.tokenizer, name)

        observed = TokenCounter(self.tokenizer)
        with torch.inference_mode():
            audio = torch.from_numpy(np.ascontiguousarray(window, dtype=np.float32)).to(
                next(self.model.parameters()).device)
            features = self.model.encode_speech(audio.unsqueeze(0))
            raw, self.state = self.model.streaming_generate_step(
                audio_features=features, streaming_state=self.state,
                tokenizer=observed, max_new_tokens=self.max_tokens, temperature=0.0)
        elapsed = time.monotonic() - entered
        spans, self.previous_speaker, flags = parse_chunk(raw, self.previous_speaker)
        if observed.count >= self.max_tokens:
            flags.append("TOKEN_LIMIT_REACHED")
        item = {"schema_version": "vibevoice.chunk.v1", "chunk_index": self.index,
                "input_samples": [start, min(start + self.geometry.window, self.received)],
                "target_samples": [start, min(start + self.geometry.advance, self.received)],
                "target_seconds": [start / self.geometry.rate,
                                   min(start + self.geometry.advance, self.received) / self.geometry.rate],
                "raw_text": raw, "spans": spans, "flags": flags,
                "decode_seconds": round(elapsed, 3), "output_tokens": observed.count}
        self.index += 1
        self.buffer = self.buffer[self.geometry.advance:].copy()
        return item

    def push(self, samples: np.ndarray) -> list[dict]:
        if self.finished:
            raise ValueError("STREAM_FINISHED")
        pcm = np.asarray(samples, dtype=np.float32)
        if pcm.ndim != 1 or not np.isfinite(pcm).all():
            raise ValueError("INVALID_PCM")
        self.received += len(pcm)
        self.buffer = np.concatenate((self.buffer, pcm))
        out = []
        while len(self.buffer) >= self.geometry.window:
            out.append(self._decode(self.buffer[:self.geometry.window]))
        return out

    def finish(self) -> list[dict]:
        if self.finished:
            raise ValueError("STREAM_FINISHED")
        self.finished = True
        out = []
        while len(self.buffer):
            window = np.zeros(self.geometry.window, dtype=np.float32)
            window[:len(self.buffer)] = self.buffer
            out.append(self._decode(window))
        return out


def compute_dtype_label(args) -> str:
    return "bfloat16" if args.device == "cuda" or args.cpu_dtype == "bfloat16" else "float32"


def load_runtime(args):
    source = Path(args.source).resolve()
    model_dir = Path(args.model).resolve()
    if not (source / "vibevoice" / "modular" / "modeling_vibevoice_asr.py").is_file():
        raise ValueError("SOURCE_MISSING: supply a pinned Microsoft VibeVoice checkout")
    pinned = json.loads((Path(__file__).resolve().parents[1] / "config" /
                         "vibevoice-candidate.v1.json").read_text())
    if source_commit(source) != pinned["source_commit"]:
        raise ValueError("SOURCE_VERSION_MISMATCH")
    import subprocess
    if subprocess.run(["git", "-C", str(source), "status", "--porcelain", "--untracked-files=no"],
                      capture_output=True, text=True, check=True).stdout.strip():
        raise ValueError("SOURCE_DIRTY")
    metadata = model_dir / ".cache" / "huggingface" / "download" / "config.json.metadata"
    if metadata.is_file() and metadata.read_text().splitlines()[0] != pinned["model_revision"]:
        raise ValueError("MODEL_VERSION_MISMATCH")
    geometry = Geometry.from_checkpoint(model_dir)
    sys.path.insert(0, str(source))
    ffmpeg = Path(args.ffmpeg_bin).resolve() if args.ffmpeg_bin else Path(sys.executable).resolve().parent / "ffmpeg"
    ffprobe = Path(args.ffprobe_bin).resolve() if args.ffprobe_bin else Path(sys.executable).resolve().parent / "ffprobe"
    if not ffmpeg.is_file() or not ffprobe.is_file():
        raise ValueError("ENGINE_MISSING: specify ffmpeg and ffprobe binaries")
    if ffmpeg.parent != ffprobe.parent:
        raise ValueError("ENGINE_MISSING: ffmpeg and ffprobe must share a directory")
    os.environ["PATH"] = str(ffmpeg.parent) + os.pathsep + os.environ.get("PATH", "")
    import torch
    from vibevoice.modular.modeling_vibevoice_asr import VibeVoiceASRForConditionalGeneration
    from vibevoice.processor.vibevoice_asr_processor import VibeVoiceASRProcessor
    from vibevoice.processor.audio_utils import load_audio_use_ffmpeg

    processor = VibeVoiceASRProcessor.from_pretrained(str(model_dir), local_files_only=True)
    if processor.tokenizer.text_chunk_end_id is None:
        raise ValueError("MODEL_NOT_READY: missing <|text_chunk_end|>")
    torch.set_num_threads(args.threads)
    if args.device == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA_NOT_AVAILABLE")
    loaded_at = time.monotonic()
    model = VibeVoiceASRForConditionalGeneration.from_pretrained(
        str(model_dir), dtype=torch.bfloat16 if compute_dtype_label(args) == "bfloat16" else torch.float32,
        attn_implementation="sdpa", local_files_only=True).to(args.device).eval()
    if args.quantization == "dynamic_int8":
        if args.device != "cpu":
            raise ValueError("DYNAMIC_INT8_CPU_ONLY")
        import gc
        from torch.ao.quantization import quantize_dynamic
        torch.backends.quantized.engine = "x86"
        model = quantize_dynamic(model, {torch.nn.Linear}, dtype=torch.qint8, inplace=True)
        gc.collect()
    # The Microsoft acoustic tokenizer samples Gaussian latents even with
    # temperature=0 text decoding. Seed before the first prompt/audio step.
    torch.manual_seed(args.seed)
    load_seconds = time.monotonic() - loaded_at
    return source, model_dir, geometry, model, processor.tokenizer, load_seconds, load_audio_use_ffmpeg


def source_commit(source: Path) -> str:
    import subprocess
    return subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()


def read_pcm_frame(source, sample_rate: int):
    """Return (PCM, raw bytes), or None only for the explicit end marker."""
    header = source.read(4)
    if len(header) != 4:
        raise EOFError("PCM_STREAM_INTERRUPTED")
    size = struct.unpack("<I", header)[0]
    if size == 0:
        return None
    if size % 4 or size > sample_rate * 4:
        raise ValueError("INVALID_PCM_FRAME")
    payload = source.read(size)
    if len(payload) != size:
        raise EOFError("PCM_STREAM_INTERRUPTED")
    return np.frombuffer(payload, dtype="<f4"), payload


def run_file(args) -> Path:
    audio_path = Path(args.audio).resolve()
    output = Path(args.output).resolve()
    if not audio_path.is_file() or output.exists():
        raise ValueError("INPUT_MISSING_OR_OUTPUT_EXISTS")
    source, model_dir, geometry, model, tokenizer, load_seconds, load_audio_use_ffmpeg = load_runtime(args)
    audio, _ = load_audio_use_ffmpeg(str(audio_path), resample=True, target_sr=geometry.rate)
    if args.max_seconds:
        audio = audio[:round(args.max_seconds * geometry.rate)]
    if not len(audio):
        raise ValueError("EMPTY_AUDIO")
    stream = VibeVoiceStream(model, tokenizer, geometry,
                             context_info=args.context_info, max_tokens=args.max_tokens)
    output.mkdir(parents=True)
    log = output / "chunks.jsonl"
    chunks = []
    started = time.monotonic()
    feed_samples = round(geometry.rate * args.frame_ms / 1000)
    with log.open("w") as handle:
        for offset in range(0, len(audio), feed_samples):
            for item in stream.push(audio[offset:offset + feed_samples]):
                chunks.append(item)
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")
                handle.flush()
                print(f"chunk {item['chunk_index']} {item['target_seconds']} {item['raw_text']}", flush=True)
        for item in stream.finish():
            chunks.append(item)
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            handle.flush()
            print(f"chunk {item['chunk_index']} {item['target_seconds']} {item['raw_text']}", flush=True)
    decode_seconds = time.monotonic() - started
    hit_token_limit = any("TOKEN_LIMIT_REACHED" in chunk["flags"] for chunk in chunks)
    if not hit_token_limit:
        render(chunks, output / "meeting_transcript.md", "VibeVoice 原生前瞻稿",
               quantization=args.quantization, compute_dtype=compute_dtype_label(args))
        (output / "native").mkdir()
        render(chunks, output / "native" / "meeting_transcript.md", "VibeVoice 原生前瞻稿",
               quantization=args.quantization, compute_dtype=compute_dtype_label(args))
    metadata = {"schema_version": "vibevoice.candidate.v1", "source_commit": source_commit(source),
                "model": model_dir.name, "model_index_sha256": sha256((model_dir / "model.safetensors.index.json").read_bytes()).hexdigest(),
                "audio_sha256": sha256(audio_path.read_bytes()).hexdigest(),
                "sample_rate": geometry.rate, "advance_samples": geometry.advance,
                "lookahead_samples": geometry.lookahead, "audio_seconds": len(audio) / geometry.rate,
                "replay_frame_ms": args.frame_ms,
                "chunk_count": len(chunks), "model_load_seconds": round(load_seconds, 3),
                "decode_seconds": round(decode_seconds, 3), "review_status": "not_run",
                "quantization": args.quantization, "compute_dtype": compute_dtype_label(args),
                "seed": args.seed,
                "peak_rss_bytes": peak_rss_bytes(),
                "status": "token_limit_failed" if hit_token_limit else "completed"}
    (output / "run.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    if hit_token_limit:
        raise ValueError("TOKEN_LIMIT_REACHED: raw chunks retained, no final transcript published")
    return output


def run_pcm_stdin(args) -> Path:
    """Read little-endian f32 mono 24 kHz frames; a zero length explicitly ends.

    An unexpected EOF is a capture failure: retain emitted chunks, never pad or
    publish the unconfirmed tail as a successful meeting transcript.
    """
    output = Path(args.output).resolve()
    if output.exists():
        raise ValueError("OUTPUT_EXISTS")
    source, model_dir, geometry, model, tokenizer, load_seconds, _ = load_runtime(args)
    stream = VibeVoiceStream(model, tokenizer, geometry,
                             context_info=args.context_info, max_tokens=args.max_tokens)
    output.mkdir(parents=True)
    chunks = []
    pcm_hash = sha256()
    started = time.monotonic()
    failure = None
    with (output / "chunks.jsonl").open("w") as handle:
        while True:
            try:
                frame = read_pcm_frame(sys.stdin.buffer, geometry.rate)
                if frame is None:
                    produced = stream.finish()
                else:
                    pcm, payload = frame
                    pcm_hash.update(payload)
                    produced = stream.push(pcm)
            except Exception as error:
                failure = str(error) if isinstance(error, (EOFError, ValueError)) else type(error).__name__
                break
            for item in produced:
                chunks.append(item)
                line = json.dumps(item, ensure_ascii=False)
                handle.write(line + "\n")
                handle.flush()
                print(line, flush=True)
            if frame is None:
                break
    if failure is None and any("TOKEN_LIMIT_REACHED" in c["flags"] for c in chunks):
        failure = "TOKEN_LIMIT_REACHED"
    metadata = {"schema_version": "vibevoice.candidate.v1", "source_commit": source_commit(source),
                "model": model_dir.name, "input_mode": "pcm_stdin", "pcm_sha256": pcm_hash.hexdigest(),
                "sample_rate": geometry.rate, "advance_samples": geometry.advance,
                "lookahead_samples": geometry.lookahead,
                "audio_seconds": stream.received / geometry.rate, "chunk_count": len(chunks),
                "model_load_seconds": round(load_seconds, 3),
                "decode_seconds": round(time.monotonic() - started, 3),
                "quantization": args.quantization, "compute_dtype": compute_dtype_label(args),
                "seed": args.seed,
                "peak_rss_bytes": peak_rss_bytes(),
                "status": "completed" if failure is None else "failed",
                "error_code": failure}
    (output / "run.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    if failure:
        raise ValueError(failure)
    (output / "native").mkdir()
    render(chunks, output / "native" / "meeting_transcript.md", "VibeVoice 原生前瞻稿",
           quantization=args.quantization, compute_dtype=compute_dtype_label(args))
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline VibeVoice streaming candidate replay")
    parser.add_argument("--source", required=True, help="Pinned local Microsoft VibeVoice source checkout")
    parser.add_argument("--model", required=True, help="Complete local ASR Streaming checkpoint")
    input_group = parser.add_mutually_exclusive_group(required=True)
    input_group.add_argument("--audio")
    input_group.add_argument("--pcm-stdin", action="store_true")
    parser.add_argument("--output", required=True, help="New private result directory")
    parser.add_argument("--context-info")
    parser.add_argument("--max-seconds", type=float)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--frame-ms", type=int, default=100)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--cpu-dtype", choices=("float32", "bfloat16"), default="float32",
                        help="CPU arithmetic dtype; BF16 preserves checkpoint weight storage")
    parser.add_argument("--quantization", choices=("none", "dynamic_int8"), default="none")
    parser.add_argument("--seed", type=int, default=0,
                        help="Seed Microsoft's stochastic acoustic tokenizer for repeatable probes")
    parser.add_argument("--ffmpeg-bin", help="Explicit local FFmpeg binary for source mode")
    parser.add_argument("--ffprobe-bin", help="Explicit local FFprobe binary for source mode")
    args = parser.parse_args()
    if not 20 <= args.frame_ms <= 1000 or args.max_tokens <= 0 or args.threads <= 0:
        parser.error("frame-ms must be 20–1000; max-tokens and threads must be positive")
    if args.quantization == "dynamic_int8" and args.cpu_dtype != "float32":
        parser.error("dynamic_int8 requires --cpu-dtype float32")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1")
    if args.pcm_stdin:
        run_pcm_stdin(args)
    else:
        print(run_file(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
