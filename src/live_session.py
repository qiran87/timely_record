"""Production in-memory PCM session for live microphone transcription.

The only durable content written here is confirmed text in live_journal.
Transport is framed binary stdin and bounded JSONL stdout. No PCM paths exist.
"""
from __future__ import annotations

import audioop
from collections import deque
import json
import os
from pathlib import Path
import struct
import sys
import time
import uuid

import numpy as np

from live_algorithm import (AlgorithmConfig, CanonicalFrameClock, LiveOverloaded,
                                PcmWindow, confirmed_group, speaker_evidence,
                                vad_absolute_range, verified_split_group)
from live_asr import ParaformerPreview, SenseVoiceFinal
from live_journal import JournalWriter
from live_nemotron import LiveNemotron

MAGIC = b"TRL1"
HEADER = struct.Struct("<4sBBHI")
AUDIO_META = struct.Struct("<16sQQIBBI")
MAX_CONTROL = 16 * 1024
MAX_AUDIO = AUDIO_META.size + 96_000 * 4 // 5  # 200 ms at 96 kHz


class LiveSessionError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        part = stream.read(size - len(data))
        if not part:
            raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        data.extend(part)
    return bytes(data)


def read_frame(stream):
    raw = stream.read(HEADER.size)
    if not raw:
        return None
    if len(raw) != HEADER.size:
        raise LiveSessionError("LIVE_PROTOCOL_INVALID")
    magic, version, kind, reserved, length = HEADER.unpack(raw)
    if magic != MAGIC or version != 1 or reserved or kind not in (1, 2, 3) or length > (MAX_AUDIO if kind == 2 else MAX_CONTROL):
        raise LiveSessionError("LIVE_PROTOCOL_INVALID")
    return kind, read_exact(stream, length)


def json_control(payload):
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, ValueError) as error:
        raise LiveSessionError("LIVE_PROTOCOL_INVALID") from error
    if not isinstance(value, dict):
        raise LiveSessionError("LIVE_PROTOCOL_INVALID")
    return value


def emit(session_id, seq, kind, **fields):
    event = {"schema_version": "live.event.v1", "session_id": session_id,
             "event_seq": seq, "kind": kind, **fields}
    sys.stdout.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def safe_run_path(root: Path, job_id: str, run_id: str) -> Path:
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise LiveSessionError("LIVE_PATH_INVALID")
    for value in (job_id, run_id):
        try:
            if str(uuid.UUID(value)) != value:
                raise ValueError()
        except ValueError as error:
            raise LiveSessionError("LIVE_PATH_INVALID") from error
    run = root / "runs" / job_id / run_id
    for item in (root / "runs", root / "runs" / job_id, run):
        if item.is_symlink():
            raise LiveSessionError("LIVE_PATH_INVALID")
    return run


def nemo_library(runtime):
    speaker = Path(runtime["speaker_runner_command"][0])
    names = ("libnemo_speech_asr_c.1.dylib", "libnemo_speech_asr_c.dylib",
             "nemo_speech_asr_c.dll", "libnemo_speech_asr_c.so")
    for lib_dir in (speaker.parent, speaker.parent.parent / "lib"):
        for name in names:
            path = lib_dir / name
            if path.is_file():
                return path
    raise LiveSessionError("NEMO_LIBRARY_MISSING")


class StatefulResampler:
    def __init__(self):
        self.rate = None
        self.state = None
        self.input_count = 0
        self.output_count = 0

    def convert(self, samples, rate):
        if not 8000 <= rate <= 96000 or (self.rate is not None and self.rate != rate):
            raise LiveSessionError("DEVICE_LOST")
        self.rate = rate
        if rate == 16000:
            result = np.ascontiguousarray(samples, dtype=np.float32)
        else:
            # Python 3.11 audioop.ratecv carries its filter state across frames.
            pcm = (np.clip(samples, -1, 1) * 32767).astype('<i2').tobytes()
            converted, self.state = audioop.ratecv(pcm, 2, 1, rate, 16000, self.state)
            result = np.frombuffer(converted, dtype='<i2').astype(np.float32) / 32768
        self.input_count += len(samples)
        self.output_count += len(result)
        if abs(self.output_count - round(self.input_count * 16000 / rate)) > 1:
            raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        return result


class LiveSession:
    def __init__(self, request: dict, runtime: dict):
        self.request = request
        self.session_id = request["session_id"]
        self.run = safe_run_path(Path(request["managed_data_root"]), request["job_id"], request["run_id"])
        self.config = AlgorithmConfig()
        if (request.get("algorithm_config_sha256") != self.config.digest() or
            request.get("asr_strategy_id") != "B1"):
            raise LiveSessionError("ENGINE_INCOMPATIBLE")
        if not 0 < request.get("remaining_capture_ms", 0) <= 3_600_000:
            raise LiveSessionError("LIVE_DURATION_LIMIT")
        model = Path(runtime["model_root"])
        if not model.is_absolute() or not model.is_dir():
            raise LiveSessionError("MODEL_NOT_READY")
        preview_dir = Path(request["preview_model_root"])
        if not preview_dir.is_absolute() or not preview_dir.is_dir():
            raise LiveSessionError("MODEL_NOT_READY")
        import sherpa_onnx
        vad_config = sherpa_onnx.VadModelConfig()
        vad_config.silero_vad.model = str(model / "shared/silero-vad/silero_vad.onnx")
        vad_config.silero_vad.threshold = self.config.vad_on
        vad_config.silero_vad.min_silence_duration = self.config.tail_silence_ms / 1000
        vad_config.silero_vad.min_speech_duration = self.config.min_speech_ms / 1000
        vad_config.silero_vad.max_speech_duration = self.config.max_segment_ms / 1000
        vad_config.sample_rate = 16000
        self.vad = sherpa_onnx.VoiceActivityDetector(vad_config, buffer_size_in_seconds=17)
        asr = model / "asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
        threads = min(2, max(1, os.cpu_count() or 1))
        self.final_asr = SenseVoiceFinal(asr / "model.int8.onnx", asr / "tokens.txt", threads)
        self.preview = ParaformerPreview(preview_dir, threads)
        self.nemo = LiveNemotron(nemo_library(runtime), model / "speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf")
        self.event_seq = 0
        self.journal = None
        self.clock = CanonicalFrameClock()
        self.resampler = StatefulResampler()
        self.pcm = PcmWindow(self.config.pcm_limit_samples)
        self.frames = deque()
        self.evidence_gaps = deque()
        self.source_seq = 0
        self.committed_end = 0
        self.active_start = None
        self.preview_id = None
        self.preview_revision = 0
        self.last_preview = ""
        self.vad_epoch_start = 0
        self.last_nemo_poll = 0
        self.pending_speaker_revisions = deque()
        self.started = False

    def _emit(self, kind, **fields):
        self.event_seq += 1
        emit(self.session_id, self.event_seq, kind, **fields)

    def ready(self):
        self._emit("ready", algorithm_config_sha256=self.config.digest())

    def start(self, value):
        if self.started or value != {"session_id": self.session_id} or self.run.exists():
            raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        self.run.mkdir(parents=True, mode=0o700)
        self.journal = JournalWriter(self.run / "live_transcript.journal.v1.jsonl")
        item = self.journal.append("started", {"session_id": self.session_id,
                                               "capture_index": self.request["capture_index"]})
        self.started = True
        self._emit("started", journal_seq=item["seq"], journal_hash=item["entry_hash"])

    def _nemo_poll(self, finish=False):
        old = self.nemo.next_frame
        missing, fresh = self.nemo.finish() if finish else self.nemo.poll()
        if missing:
            self.evidence_gaps.append((round(old * self.nemo.frame_seconds * 16000),
                                       round((old + missing) * self.nemo.frame_seconds * 16000)))
        self.frames.extend(fresh)
        if fresh and self.journal:
            self._revise_speakers()
        while self.frames and round(self.frames[0][0] * self.nemo.frame_seconds * 16000) < self.pcm.start:
            self.frames.popleft()

    def _revise_speakers(self):
        current_end = self.clock.next_canonical
        retained = deque()
        for item in self.pending_speaker_revisions:
            if current_end > item["end"] + 2 * 16000:
                continue
            evidence = speaker_evidence(self.frames, self.nemo.frame_seconds,
                                        item["start"], item["end"], self.config,
                                        self.evidence_gaps)
            if evidence["speaker_status"] != "assigned" or len(evidence["speaker_ids"]) != 1:
                retained.append(item)
                continue
            payload = {"segment_id": item["segment_id"], "previous_revision": 0,
                       "revision": 1, "speaker_status": "assigned",
                       "speaker_ids": evidence["speaker_ids"]}
            saved = self.journal.append("speaker_revision", payload)
            self._emit("speaker_revision", **payload, journal_seq=saved["seq"],
                       journal_hash=saved["entry_hash"])
        self.pending_speaker_revisions = retained

    def _submit(self, start, end):
        start = max(start, self.committed_end)
        if end <= start:
            return
        while end - start > 8 * 16000:
            self._submit(start, start + 8 * 16000)
            start += 8 * 16000
        if start < self.pcm.start or end > self.pcm.end:
            raise LiveSessionError("LIVE_OVERLOADED")
        self.source_seq += 1
        text = self.final_asr.decode(self.pcm.read(start, end))
        self._nemo_poll()
        if text:
            evidence = speaker_evidence(self.frames, self.nemo.frame_seconds, start, end,
                                        self.config, self.evidence_gaps)
            event_id = f"event_{self.source_seq:05d}"
            group = confirmed_group(event_id, start, end, text, evidence, self.config)
            points = [p for p in evidence["change_points"] if start + 6400 <= p <= end - 6400]
            if 1 <= len(points) <= 2:
                bounds = [start, *points, end]
                parts = []
                deadline = time.monotonic() + self.config.second_decode_budget_ms / 1000
                for a, b in zip(bounds, bounds[1:]):
                    if time.monotonic() >= deadline:
                        break
                    sub = speaker_evidence(self.frames, self.nemo.frame_seconds, a, b,
                                           self.config, self.evidence_gaps)
                    if sub["speaker_status"] != "assigned":
                        break
                    parts.append({"sample_start": a, "sample_end": b, "speaker_evidence": sub,
                                  "independent_asr_text": self.final_asr.decode(self.pcm.read(a, b))})
                if len(parts) == len(bounds) - 1:
                    group = verified_split_group(event_id, start, end, text, parts, self.config) or group
            segments = []
            for part in group["segments"]:
                segments.append({"segment_id": part["segment_id"], "source_event_id": event_id,
                                 "raw_asr_text": part["raw_asr_text"],
                                 "canonical_sample_start": part["sample_start"],
                                 "canonical_sample_end": part["sample_end"],
                                 "start_ms": part["start_ms"], "end_ms": part["end_ms"],
                                 "speaker_ids": part["speaker_ids"],
                                 "speaker_status": part["speaker_status"],
                                 "speaker_revision": 0, "flags": part["flags"]})
            group_id = f"group_{self.source_seq:05d}"
            payload = {"final_group_id": group_id,
                       "replaces_preview_segment_id": self.preview_id,
                       "algorithm_config_sha256": self.config.digest(), "segments": segments}
            item = self.journal.append("final", payload)
            self._emit("final", **payload, journal_seq=item["seq"], journal_hash=item["entry_hash"])
            for segment in segments:
                if segment["speaker_status"] == "unknown" and segment["flags"] == ["speaker_uncertain"]:
                    self.pending_speaker_revisions.append({"segment_id": segment["segment_id"],
                                                           "start": segment["canonical_sample_start"],
                                                           "end": segment["canonical_sample_end"]})
            while len(self.pending_speaker_revisions) > 16:
                self.pending_speaker_revisions.popleft()
        elif self.preview_id:
            self._emit("preview_clear", preview_segment_id=self.preview_id, reason_code="ASR_EMPTY")
        if not text:
            gap = self.journal.append("gap", {"reason_code": "ASR_EMPTY",
                "canonical_sample_start": start, "canonical_sample_end": end})
            self._emit("gap", reason_code="ASR_EMPTY", start_ms=start // 16,
                       end_ms=end // 16, journal_seq=gap["seq"], journal_hash=gap["entry_hash"])
        self.committed_end = end
        self.active_start = None
        self.preview_id = None
        self.preview_revision = 0
        self.last_preview = ""
        self.preview.end_segment()
        self.pcm.release_before(max(self.pcm.start, min(self.pcm.end, end - 8000)))

    def audio(self, payload):
        if not self.started or len(payload) < AUDIO_META.size:
            raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        identity, seq, input_start, rate, channels, fmt, count = AUDIO_META.unpack_from(payload)
        if (identity != uuid.UUID(self.session_id).bytes or channels != 1 or fmt != 1 or
            not 8000 <= rate <= 96000 or not 1 <= count <= rate // 5 or
            len(payload) != AUDIO_META.size + count * 4):
            raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        samples = np.frombuffer(payload, dtype='<f4', offset=AUDIO_META.size)
        if not np.isfinite(samples).all() or np.max(np.abs(samples)) > 1.001:
            raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        canonical = self.resampler.convert(samples, rate)
        start, end = self.clock.accept(seq, input_start, rate, count, len(canonical))
        if end > self.request["remaining_capture_ms"] * 16 or start != self.pcm.end:
            raise LiveSessionError("LIVE_DURATION_LIMIT")
        self.pcm.append(start, canonical)
        self.vad.accept_waveform(canonical)
        self.nemo.push(canonical)
        if end - self.last_nemo_poll >= self.config.nemo_poll_ms * 16:
            self._nemo_poll()
            self.last_nemo_poll = end
        speaking = self.vad.is_speech_detected()
        if speaking:
            if self.active_start is None:
                self.active_start = max(self.committed_end, self.pcm.start, start - 8000)
                self.preview_id = f"preview_{self.source_seq + 1:05d}"
            value = self.preview.push(canonical)
            if value and value != self.last_preview:
                self.preview_revision += 1
                self.last_preview = value
                self._emit("partial", preview_segment_id=self.preview_id,
                           preview_revision=self.preview_revision, text=value,
                           start_ms=self.active_start // 16, end_ms=end // 16)
        while not self.vad.empty():
            segment = self.vad.front
            a, b = vad_absolute_range(self.vad_epoch_start, int(segment.start),
                                      len(segment.samples), self.active_start)
            self._submit(a, b)
            self.vad.pop()
        if self.active_start is not None and end - self.active_start >= 8 * 16000:
            self._submit(self.active_start, self.active_start + 8 * 16000)
            self.vad.reset()
            self.vad_epoch_start = end
        if self.active_start is None and self.vad.empty() and not speaking:
            # Silence can last an hour; keep only a short in-memory preroll.
            self.pcm.release_before(max(self.pcm.start, self.pcm.end - 2 * 16000))
            while self.frames and round(self.frames[0][0] * self.nemo.frame_seconds * 16000) < self.pcm.start:
                self.frames.popleft()

    def stop(self, value):
        if (not self.started or value.get("session_id") != self.session_id or
            value.get("reason_code") not in ("USER_PAUSED", "USER_FINISHED", "DURATION_LIMIT", "DEVICE_LOST", "LIVE_OVERLOADED")):
            raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        self.vad.flush()
        while not self.vad.empty():
            segment = self.vad.front
            a, b = vad_absolute_range(self.vad_epoch_start, int(segment.start),
                                      len(segment.samples), self.active_start)
            self._submit(a, b)
            self.vad.pop()
        if self.active_start is not None and self.pcm.end > self.active_start:
            self._submit(self.active_start, self.pcm.end)
        self._nemo_poll(finish=True)
        previous_seq, previous_hash = self.journal.seq, self.journal.hash
        payload = {"reason_code": value["reason_code"], "previous_seq": previous_seq,
                   "previous_hash": previous_hash, "canonical_sample_end": self.clock.next_canonical}
        item = self.journal.append("stopped", payload)
        self._emit("stopped", reason_code=value["reason_code"],
                   captured_ms=self.clock.next_canonical // 16,
                   journal_seq=item["seq"], journal_hash=item["entry_hash"])
        return 0

    def close(self):
        if self.journal:
            self.journal.close()
        self.nemo.close()
        self.preview.close()
        self.final_asr.close()


def execute(request_path: str, runtime: dict):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    if request.get("schema_version") != "live.session.request.v1":
        raise LiveSessionError("LIVE_PROTOCOL_INVALID")
    if (runtime.get("schema_version") == "runtime_manifest.v2" and
            request.get("managed_data_root") != runtime.get("managed_data_root")):
        raise LiveSessionError("LIVE_PATH_INVALID")
    session = LiveSession(request, runtime)
    try:
        session.ready()
        while frame := read_frame(sys.stdin.buffer):
            kind, payload = frame
            if kind == 1:
                session.start(json_control(payload))
            elif kind == 2:
                session.audio(payload)
            else:
                return session.stop(json_control(payload))
        raise LiveSessionError("LIVE_WORKER_EXITED")
    finally:
        session.close()
