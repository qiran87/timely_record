"""Isolated A1 replay probe. Never writes or copies microphone/audio bytes.

Run through .venv-demo/bin/python -m src.live_probe. Output is experimental
evidence, not a production live.event.v1 journal or user-facing transcript.
"""
from __future__ import annotations

import argparse
from collections import deque
import hashlib
import json
from pathlib import Path
import platform
import queue
import subprocess
import threading
import time

try:
    import resource
except ImportError:  # Windows
    resource = None

import numpy as np

from .live_algorithm import (AlgorithmConfig, CanonicalFrameClock, LiveOverloaded, PcmWindow,
                             cleanup_candidates, confirmed_group, readable_projection,
                             relation_candidate, speaker_evidence,
                             vad_absolute_range, verified_split_group)
from .live_asr import ParaformerPreview, SenseVoiceFinal
from .live_eval import _distance, _tokens
from .live_nemotron import LiveNemotron

ROOT = Path(__file__).resolve().parents[1]
MODEL_ROOT = ROOT / "model_store"
PARAFORMER = MODEL_ROOT / "desktop/asr-paraformer-streaming-bilingual-zh-en/c9d662eca7ca87765078148501659faa24e842ed"
SENSEVOICE = MODEL_ROOT / "mobile/asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
SILERO = MODEL_ROOT / "shared/silero-vad/silero_vad.onnx"
NEMOTRON = MODEL_ROOT / "desktop/speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf"
NEMO_LIB = ROOT / "deps_store/build/nemo-speech-release/extracted/nemo-speech-0.3.0-macos-x86_64-cpu/lib/libnemo_speech_asr_c.1.dylib"
FFMPEG = ROOT / "deps_store/host-tools/bin/ffmpeg"
MODEL_LOCK = ROOT / "config/live_paraformer_experiment.v1.json"


def verify_paraformer() -> dict:
    lock = json.loads(MODEL_LOCK.read_text(encoding="utf-8"))
    if (lock.get("schema_version") != "live.model-experiment.v1" or
            lock.get("local_snapshot_id") != PARAFORMER.name):
        raise RuntimeError("Streaming model lock does not match local snapshot")
    for item in lock["files"]:
        path = PARAFORMER / item["name"]
        if path.is_symlink() or not path.is_file() or path.stat().st_size != item["bytes"]:
            raise RuntimeError(f"Streaming model asset missing or size mismatch: {item['name']}")
        sha = hashlib.sha256()
        with path.open("rb") as source:
            while block := source.read(1024 * 1024):
                sha.update(block)
        if sha.hexdigest() != item["sha256"]:
            raise RuntimeError(f"Streaming model asset SHA-256 mismatch: {item['name']}")
    return lock


def _producer(audio: Path, seconds: int, ffmpeg: Path, out: queue.Queue,
              stop: threading.Event, errors: list, process_holder: dict,
              loop_source: bool = False):
    command = [str(ffmpeg), "-nostdin", "-v", "error"]
    if loop_source:
        command.extend(["-stream_loop", "-1"])
    command.extend(["-i", str(audio),
               "-t", str(seconds), "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"]
    )
    process = None
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        process_holder["process"] = process
        origin = time.monotonic()
        seq = 0
        while not stop.is_set():
            raw = process.stdout.read(1600 * 4)
            if not raw:
                break
            if len(raw) % 4:
                raise RuntimeError("Incomplete float32 frame")
            deadline = origin + seq * .1
            if deadline > time.monotonic() and stop.wait(deadline - time.monotonic()):
                break
            try:
                out.put((seq, seq * 1600, 16000,
                         np.frombuffer(raw, dtype="<f4").copy()), timeout=.05)
            except queue.Full:
                raise LiveOverloaded("LIVE_OVERLOADED: 2 second input queue reached")
            seq += 1
    except BaseException as exc:
        errors.append(str(exc))
        stop.set()
    finally:
        if process:
            if process.poll() is None:
                process.kill()
            process.wait()
        try:
            out.put_nowait(None)
        except queue.Full:
            pass


def _vad(config: AlgorithmConfig):
    import sherpa_onnx
    vad_cfg = sherpa_onnx.VadModelConfig()
    vad_cfg.silero_vad.model = str(SILERO)
    vad_cfg.silero_vad.threshold = config.vad_on
    vad_cfg.silero_vad.min_silence_duration = config.tail_silence_ms / 1000
    vad_cfg.silero_vad.min_speech_duration = config.min_speech_ms / 1000
    vad_cfg.silero_vad.max_speech_duration = config.max_segment_ms / 1000
    vad_cfg.sample_rate = 16000
    return sherpa_onnx.VoiceActivityDetector(vad_cfg, buffer_size_in_seconds=17)


def speech_detected(detector) -> bool:
    state = detector.is_speech_detected()
    if not isinstance(state, bool):
        raise RuntimeError("Unsupported sherpa VAD state API")
    return state


def run_probe(audio: Path, seconds: int, mode: str, threads: int = 2,
              ffmpeg: Path = FFMPEG, nemo_library: Path = NEMO_LIB,
              annotations: dict | None = None, loop_source: bool = False) -> dict:
    if mode not in ("A", "B1") or not audio.is_file() or not ffmpeg.is_file():
        raise ValueError("Invalid probe arguments or missing audio/ffmpeg")
    if loop_source and annotations is not None:
        raise ValueError("Looped stress replay cannot be evaluated against a single-source annotation")
    config = AlgorithmConfig()
    if mode == "B1":
        verify_paraformer()
    cpu_start = time.process_time()
    audio_hash = hashlib.sha256()
    with audio.open("rb") as source:
        while block := source.read(1024 * 1024):
            audio_hash.update(block)
    if annotations is not None:
        if (annotations.get("schema_version") != "live.annotations.v1" or
                annotations.get("source_audio_sha256") != audio_hash.hexdigest() or
                annotations.get("canonical_sample_rate") != 16000):
            raise ValueError("Annotations do not match this audio")
    targets = annotations.get("preview_targets", []) if annotations else []
    start_wall = time.monotonic()
    vad = _vad(config)
    final_asr = SenseVoiceFinal(SENSEVOICE / "model.int8.onnx", SENSEVOICE / "tokens.txt", threads)
    preview = None
    try:
        preview = ParaformerPreview(PARAFORMER, threads) if mode == "B1" else None
        nemo_instance = LiveNemotron(nemo_library, NEMOTRON)
    except BaseException:
        final_asr.close()
        if preview:
            preview.close()
        raise
    pcm = PcmWindow(config.pcm_limit_samples)
    frame_clock = CanonicalFrameClock()
    events = []
    groups = []
    metrics = {"preview_updates": 0, "preview_first_ms": None,
               "first_preview_after_candidate_start_ms": None, "nemo_copy_bytes": 0,
               "nemo_missing_frames": 0, "max_pcm_samples": 0, "max_input_queue_frames": 0,
               "finalize_latency_ms": [], "final_visible_lag_ms": [],
               "dropped_ms": 0, "cold_start_ms": 0}
    metrics["preview_target_shown_elapsed_ms"] = [None] * len(targets)
    frames = deque()
    evidence_gaps = deque()
    stream_queue = queue.Queue(maxsize=config.input_queue_limit_samples // 1600)
    stop = threading.Event()
    producer_errors = []
    process_holder = {}
    source_seq = 0
    committed_end = 0
    preview_id = None
    preview_revision = 0
    last_preview = ""
    active_start = None
    vad_epoch_start = 0
    post_reset_pending = False
    failed_reason = None

    with nemo_instance as nemo:
        metrics["cold_start_ms"] = round((time.monotonic() - start_wall) * 1000)
        capture_start_wall = time.monotonic()

        def poll_nemo(finish: bool = False):
            previous_frame = nemo.next_frame
            missing, fresh = nemo.finish() if finish else nemo.poll()
            if missing:
                gap_start = round(previous_frame * nemo.frame_seconds * 16000)
                gap_end = round((previous_frame + missing) * nemo.frame_seconds * 16000)
                evidence_gaps.append((gap_start, gap_end))
            frames.extend(fresh)
            metrics["nemo_missing_frames"] += missing

        def submit(start: int, end: int, reason: str):
            nonlocal source_seq, committed_end, preview_id, preview_revision, last_preview, active_start
            start = max(start, committed_end)
            if end <= start:
                return
            # VAD often includes padding. The core range, rather than a word
            # alignment, is the only asserted timestamp precision here.
            while end - start > config.max_segment_ms * 16:
                submit(start, start + config.max_segment_ms * 16, "max_segment")
                start += config.max_segment_ms * 16
            if start < pcm.start or end > pcm.end:
                raise LiveOverloaded("LIVE_OVERLOADED: candidate PCM unavailable")
            source_seq += 1
            clip = pcm.read(start, end)
            decision_start = time.monotonic()
            text = final_asr.decode(clip)
            if not text.strip():
                if preview:
                    preview.end_segment()
                events.append({"kind": "gap", "reason": "ASR_EMPTY",
                               "sample_start": start, "sample_end": end,
                               "experimental": True})
                events.append({"kind": "preview_clear", "preview_segment_id": preview_id,
                               "reason": "asr_empty", "experimental": True})
                committed_end = end
                preview_id = None
                preview_revision = 0
                last_preview = ""
                active_start = None
                pcm.release_before(max(pcm.start, min(pcm.end, end - 8000)))
                poll_nemo()
                while frames and round(frames[0][0] * nemo.frame_seconds * 16000) < pcm.start:
                    frames.popleft()
                while evidence_gaps and evidence_gaps[0][1] <= pcm.start:
                    evidence_gaps.popleft()
                return
            poll_nemo()
            evidence = speaker_evidence(frames, nemo.frame_seconds, start, end,
                                        config, evidence_gaps)
            event_id = f"event_{source_seq:05d}"
            group = None
            points = [p for p in evidence["change_points"] if start + 6400 <= p <= end - 6400]
            if 1 <= len(points) <= 2:
                bounds = [start, *points, end]
                parts = []
                for a, b in zip(bounds, bounds[1:]):
                    if (time.monotonic() - decision_start) * 1000 > config.second_decode_budget_ms:
                        break
                    part_evidence = speaker_evidence(frames, nemo.frame_seconds, a, b,
                                                     config, evidence_gaps)
                    if part_evidence["speaker_status"] != "assigned":
                        break
                    parts.append({"sample_start": a, "sample_end": b,
                                  "speaker_evidence": part_evidence,
                                  "independent_asr_text": final_asr.decode(pcm.read(a, b))})
                if (len(parts) == len(bounds) - 1 and
                        (time.monotonic() - decision_start) * 1000 <= config.second_decode_budget_ms):
                    group = verified_split_group(event_id, start, end, text, parts, config)
            if group is None:
                group = confirmed_group(event_id, start, end, text, evidence, config)
            group["boundary_reason"] = reason
            group["experimental"] = True
            # The second decoder is diagnostic only. A short clip can echo
            # nearby A words, so it cannot create a second authoritative B
            # segment until A2 establishes a reliable alignment oracle.
            possible = evidence["micro_turn_candidates"]
            if possible:
                item = possible[0]
                candidate_start = max(start, item["sample_start"] - 4000)
                candidate_end = min(end, item["sample_end"] + 4000)
            elif evidence["change_points"]:
                point = evidence["change_points"][0]
                candidate_start = max(start, point - 8000)
                candidate_end = min(end, point + 8000)
            else:
                candidate_start = candidate_end = 0
            if candidate_end - candidate_start >= 4000:
                candidate_text = final_asr.decode(pcm.read(candidate_start, candidate_end))
                candidate = {
                    "micro_turn_id": f"{group['source_event_id']}:candidate:1",
                    "sample_start": candidate_start, "sample_end": candidate_end,
                    "speaker_ids": [], "speaker_status": "unknown",
                    "overlap_status": "confirmed_acoustic" if evidence["speaker_status"] == "overlap" else "not_detected",
                    "text_status": "experimental_unverified",
                    "candidate_decode_length": len(candidate_text),
                    "source_decode_ids": [f"{group['source_event_id']}:main",
                                          f"{group['source_event_id']}:second"],
                }
                if annotations:
                    matches = [entry for entry in annotations.get("segments", [])
                               if any(tag in entry.get("tags", [])
                                      for tag in ("completion", "backchannel", "rapid_change"))
                               and min(candidate_end, entry["sample_end"])
                               > max(candidate_start, entry["sample_start"])]
                    if matches:
                        reference = max(matches, key=lambda entry:
                                        min(candidate_end, entry["sample_end"])
                                        - max(candidate_start, entry["sample_start"]))
                        for language in ("zh", "en"):
                            ref_tokens = _tokens(reference["text"], language)
                            if ref_tokens:
                                candidate[f"{language}_truth_units"] = len(ref_tokens)
                                candidate[f"{language}_edit_count"] = _distance(
                                    ref_tokens, _tokens(candidate_text, language))
                group["short_event_candidates"] = [candidate]
            group["readable"] = [readable_projection(segment) for segment in group["segments"]]
            group["cleanup_candidates"] = [candidate for segment in group["segments"]
                                           for candidate in cleanup_candidates(segment)]
            group["relation_candidates"] = []
            if len(group["segments"]) >= 2:
                segments = group["segments"]
                group["relation_candidates"].append(
                    relation_candidate(segments[0], segments[1],
                                       segments[2] if len(segments) > 2 else None))
            groups.append(group)
            committed_end = end
            metrics["finalize_latency_ms"].append(round((time.monotonic() - decision_start) * 1000))
            metrics["final_visible_lag_ms"].append(round((time.monotonic() - capture_start_wall - end / 16000) * 1000))
            if preview:
                preview.end_segment()
            events.append({"kind": "final", "preview_segment_id": preview_id,
                           "source_event_id": group["source_event_id"],
                           "segment_ids": [s["segment_id"] for s in group["segments"]],
                           "shown_elapsed_ms": round((time.monotonic() - capture_start_wall) * 1000),
                           "experimental": True})
            preview_id = None
            preview_revision = 0
            last_preview = ""
            active_start = None
            # Keep at most 500 ms to cover the next decode boundary.
            pcm.release_before(max(pcm.start, min(pcm.end, end - 8000)))
            while frames and round(frames[0][0] * nemo.frame_seconds * 16000) < pcm.start:
                frames.popleft()
            while evidence_gaps and evidence_gaps[0][1] <= pcm.start:
                evidence_gaps.popleft()

        worker = threading.Thread(target=_producer,
                                  args=(audio, seconds, ffmpeg, stream_queue, stop, producer_errors,
                                        process_holder, loop_source),
                                  name="live-probe-capture", daemon=True)
        worker.start()
        seq_expected = 0
        last_poll = 0
        try:
            while worker.is_alive() or not stream_queue.empty():
                try:
                    item = stream_queue.get(timeout=.1)
                except queue.Empty:
                    continue
                if item is None:
                    continue
                seq, input_sample_start, input_rate, samples = item
                if seq != seq_expected:
                    raise RuntimeError("Input seq gap; capture stopped")
                sample_start, sample_end = frame_clock.accept(
                    seq, input_sample_start, input_rate, len(samples), len(samples))
                if sample_start != pcm.end:
                    raise RuntimeError("Canonical sample clock is not monotonic")
                if sample_end - sample_start != len(samples):
                    raise RuntimeError("Canonical sample count mismatch")
                pcm.append(sample_start, samples)
                metrics["max_pcm_samples"] = max(metrics["max_pcm_samples"], pcm.retained_samples)
                metrics["max_input_queue_frames"] = max(metrics["max_input_queue_frames"], stream_queue.qsize())
                vad.accept_waveform(samples)
                nemo.push(samples)
                if (seq_expected + 1) * 100 >= last_poll + config.nemo_poll_ms:
                    poll_nemo()
                    last_poll = (seq_expected + 1) * 100
                speaking = speech_detected(vad)
                if speaking:
                    post_reset_pending = False
                    if active_start is None:
                        active_start = max(committed_end, pcm.start,
                                           sample_start - config.decode_context_ms * 16)
                        preview_id = f"preview_{source_seq+1:05d}"
                    if preview:
                        value = preview.push(samples)
                    elif pcm.end - active_start >= 19200 and seq_expected % 12 == 0:
                        # A: existing SenseVoice used as a bounded simulated
                        # preview, separate from authoritative final decoding.
                        value = final_asr.decode(pcm.read(max(active_start, pcm.end - 8*16000), pcm.end))
                    else:
                        value = last_preview
                    if value != last_preview:
                        preview_revision += 1
                        last_preview = value
                        metrics["preview_updates"] += 1
                        if metrics["preview_first_ms"] is None and value:
                            metrics["preview_first_ms"] = round((time.monotonic() - start_wall) * 1000)
                            metrics["first_preview_after_candidate_start_ms"] = round(
                                (time.monotonic() - capture_start_wall - active_start / 16000) * 1000)
                        shown_elapsed = round((time.monotonic() - capture_start_wall) * 1000)
                        for target_index, target in enumerate(targets):
                            if metrics["preview_target_shown_elapsed_ms"][target_index] is not None:
                                continue
                            if not active_start <= target["sample_end"] <= pcm.end:
                                continue
                            needle = _tokens(target["text"], target["language"])
                            haystack = _tokens(value, target["language"])
                            if needle and any(haystack[k:k+len(needle)] == needle
                                              for k in range(len(haystack)-len(needle)+1)):
                                metrics["preview_target_shown_elapsed_ms"][target_index] = shown_elapsed
                        events.append({"kind": "partial", "preview_segment_id": preview_id,
                                       "preview_revision": preview_revision,
                                       "text_length": len(value),
                                       "sample_start": active_start, "sample_end": pcm.end,
                                       "shown_elapsed_ms": shown_elapsed,
                                       "experimental": True})
                while not vad.empty():
                    segment = vad.front
                    a, b = vad_absolute_range(vad_epoch_start, int(segment.start),
                                              len(segment.samples), active_start)
                    submit(a, b, "vad_tail_or_max")
                    vad.pop()
                    post_reset_pending = False
                if active_start is not None and pcm.end - active_start >= config.max_segment_ms * 16:
                    submit(active_start, active_start + config.max_segment_ms * 16, "hard_8s_cut")
                    # Sherpa's VAD retains its own audio until it emits a
                    # segment. Reset after the hard cut so its hidden buffer
                    # cannot grow past our 17-second PCM policy on a long
                    # uninterrupted utterance. The next core range starts at
                    # committed_end, so reacquiring VAD cannot drop words.
                    vad.reset()
                    vad_epoch_start = pcm.end
                    active_start = committed_end
                    preview_id = f"preview_{source_seq+1:05d}"
                    post_reset_pending = True
                if (post_reset_pending and not speaking and
                        pcm.end - committed_end >= 2 * 16000):
                    # The VAD found no continuing speech after the reset.
                    # The idle ring retains two seconds of preroll for a later onset.
                    events.append({"kind": "preview_clear", "preview_segment_id": preview_id,
                                   "reason": "no_speech_after_hard_cut", "experimental": True})
                    active_start = None
                    preview_id = None
                    post_reset_pending = False
                if active_start is None and not speech_detected(vad):
                    pcm.release_before(max(pcm.start, pcm.end - 2 * 16000))
                    while frames and round(frames[0][0] * nemo.frame_seconds * 16000) < pcm.start:
                        frames.popleft()
                    while evidence_gaps and evidence_gaps[0][1] <= pcm.start:
                        evidence_gaps.popleft()
                seq_expected += 1
            # At stop, NeMo may still hold right-context frames. Flush them
            # before finalizing the last ASR group so tail speaker evidence is
            # considered; the stream receives no more PCM after this point.
            poll_nemo(finish=True)
            vad.flush()
            while not vad.empty():
                segment = vad.front
                a, b = vad_absolute_range(vad_epoch_start, int(segment.start),
                                          len(segment.samples), active_start)
                submit(a, b, "stop")
                vad.pop()
            if active_start is not None and pcm.end > committed_end:
                submit(active_start, pcm.end, "stop_tail")
            metrics["nemo_copy_bytes"] = nemo.copy_bytes
            if producer_errors:
                raise RuntimeError(producer_errors[0])
            if loop_source and pcm.end < seconds * 16000 - 1600:
                raise RuntimeError("Looped stress source ended before requested duration")
        except BaseException as exc:
            stop.set()
            failed_reason = str(exc)
            events.append({"kind": "gap", "reason": str(exc),
                           "last_received_sample": pcm.end,
                           "last_confirmed_sample": groups[-1]["segments"][-1]["sample_end"] if groups else 0,
                           "experimental": True})
        finally:
            stop.set()
            process = process_holder.get("process")
            if process and process.poll() is None:
                process.kill()
            worker.join(timeout=3)
            metrics["nemo_copy_bytes"] = nemo.copy_bytes
            final_asr.close()
            if preview:
                preview.close()

    metrics["wall_ms"] = round((time.monotonic() - start_wall) * 1000)
    metrics["audio_ms"] = round(pcm.end * 1000 / 16000)
    metrics["process_cpu_seconds"] = round(time.process_time() - cpu_start, 3)
    if resource:
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        metrics["peak_rss_bytes"] = int(rss if platform.system() == "Darwin" else rss * 1024)
    else:
        metrics["peak_rss_bytes"] = None
    metrics["realtime_factor"] = round((metrics["wall_ms"] - metrics["cold_start_ms"])
                                       / max(1, metrics["audio_ms"]), 3)
    return {"schema_version": "live.probe.v1", "experimental": True,
            "loop_source": loop_source,
            "status": "failed" if failed_reason else "completed",
            "error": failed_reason, "mode": mode,
            "source_audio_sha256": audio_hash.hexdigest(),
            "algorithm_config_sha256": config.digest(), "algorithm_config": vars(config),
            "metrics": metrics, "groups": groups, "events": events}


def main():
    parser = argparse.ArgumentParser(description="Isolated live algorithm replay; no audio output")
    parser.add_argument("audio", type=Path)
    parser.add_argument("--seconds", type=int, default=12)
    parser.add_argument("--mode", choices=("A", "B1"), default="B1")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--ffmpeg", type=Path, default=FFMPEG)
    parser.add_argument("--nemo-library", type=Path, default=NEMO_LIB)
    parser.add_argument("--loop-source", action="store_true",
                        help="repeat the existing audio in memory for resource stress only")
    parser.add_argument("--annotations", type=Path,
                        help="private human labels for in-memory preview latency matching")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 3600 or not 1 <= args.threads <= 4:
        parser.error("seconds must be 1..3600 and threads 1..4")
    if args.report.suffix.lower() != ".json" or args.report.exists():
        parser.error("--report must be a new .json file")
    annotations = json.loads(args.annotations.read_text(encoding="utf-8")) if args.annotations else None
    report = run_probe(args.audio, args.seconds, args.mode, args.threads,
                       args.ffmpeg, args.nemo_library, annotations, args.loop_source)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(args.report), "mode": args.mode,
                      "status": report["status"], "error": report["error"],
                      "groups": len(report["groups"]), "metrics": report["metrics"]}, ensure_ascii=False))
    if report["status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
