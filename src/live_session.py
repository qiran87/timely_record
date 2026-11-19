"""Production in-memory PCM session for live microphone transcription.

The only durable content written here is confirmed text in live_journal.
Transport is framed binary stdin and bounded JSONL stdout. No PCM paths exist.
"""
from __future__ import annotations

import audioop
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import struct
import sys
from threading import Event
import time
import uuid

import numpy as np

from live_algorithm import (AlgorithmConfig, LiveB2Config, WholeSpanConfig, CanonicalFrameClock, LiveOverloaded,
                                PcmWindow, bounded_quiet_cut, confirmed_group, speaker_evidence,
                                vad_absolute_range, verified_split_group)
from live_asr import ParaformerPreview, SenseVoiceFinal
from live_asr_models import MODEL_FILES, OfflineFinalASR, LocalASRError, verify_candidate_assets
from live_journal import JournalWriter
from live_nearline import chosen_edits, intra_candidates, seam_candidate, seam_risk, strong_acoustic_choice, text_hash
from live_hotwords import ExactHotwords, HotwordConfigError
from boundary_lexical import comparable
from live_boundary_review import choose_with_context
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


def emit(session_id, seq, kind, *, version=1, **fields):
    event = {"schema_version": f"live.event.v{version}", "session_id": session_id,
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
        self.strategy_version = 3 if request.get('schema_version') == 'live.session.request.v3' else 2 if request.get('schema_version') == 'live.session.request.v2' else 1
        # B3 is an opt-in request, but preserves the v2 event/journal schema.
        self.contract_version = min(self.strategy_version, 2)
        self.session_id = request["session_id"]
        self.run = safe_run_path(Path(request["managed_data_root"]), request["job_id"], request["run_id"])
        self.config = (WholeSpanConfig() if self.strategy_version == 3 else
                       LiveB2Config() if self.strategy_version == 2 else AlgorithmConfig())
        if (request.get("algorithm_config_sha256") != self.config.digest() or
            request.get("asr_strategy_id") != ('B3' if self.strategy_version == 3 else 'B2' if self.strategy_version == 2 else 'B1')):
            raise LiveSessionError("ENGINE_INCOMPATIBLE")
        if not 0 < request.get("remaining_capture_ms", 0) <= 3_600_000:
            raise LiveSessionError("LIVE_DURATION_LIMIT")
        if self.strategy_version != 2 and request.get('hotword_corrections'):
            raise LiveSessionError('LIVE_PROTOCOL_INVALID')
        try:
            self.hotwords = ExactHotwords(request.get('hotword_corrections', []))
        except HotwordConfigError as error:
            raise LiveSessionError('LIVE_PROTOCOL_INVALID') from error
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
        threads = min(2, max(1, os.cpu_count() or 1))
        if self.strategy_version == 3:
            final = request.get('final_asr')
            if (not isinstance(final, dict) or final.get('model_id') not in MODEL_FILES or
                    not isinstance(final.get('model_dir'), str) or
                    not Path(final['model_dir']).is_absolute()):
                raise LiveSessionError("MODEL_NOT_READY")
            try:
                self.final_asset_lock_sha256 = verify_candidate_assets(final['model_id'],
                                                                        Path(final['model_dir']))
                self.final_asr = OfflineFinalASR(final['model_id'], Path(final['model_dir']),
                                                  threads=threads, max_seconds=10)
            except LocalASRError as error:
                raise LiveSessionError("MODEL_NOT_READY") from error
        else:
            asr = model / "asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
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
        self.recent_segments = {}
        self.last_segment = None
        self.pending_preview = None
        self.review_ranker = None
        self.review_pending = []
        self.review_future = None
        self.review_batch = []
        self.review_enabled = (self.strategy_version == 2 or
                               self.strategy_version == 3 and request.get('nearline_review') is True)
        self.review_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='live-nearline') if self.review_enabled else None
        self.review_cancel = Event()
        self.review_llama = Path(runtime.get('llama_path', ''))
        self.review_model = model / 'summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
        if self.strategy_version == 3 and self.review_enabled and (
                not self.review_llama.is_file() or not self.review_model.is_file()):
            raise LiveSessionError("MODEL_NOT_READY")
        self.seam_buckets = {}
        self.review_metrics = {'seams_decoded': 0, 'reviewed_cut_ms': [],
                               'candidates': 0, 'model_calls': 0,
                               'model_failures': 0, 'text_revisions': 0}

    def _emit(self, kind, **fields):
        self.event_seq += 1
        emit(self.session_id, self.event_seq, kind, version=self.contract_version, **fields)

    def ready(self):
        fields = {"algorithm_config_sha256": self.config.digest()}
        if self.strategy_version == 3:
            fields["asr_strategy_id"] = "B3"
            fields["final_asr_model_id"] = self.request["final_asr"]["model_id"]
            fields["final_asset_lock_sha256"] = self.final_asset_lock_sha256
        self._emit("ready", **fields)

    def start(self, value):
        if self.started or value != {"session_id": self.session_id} or self.run.exists():
            raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        self.run.mkdir(parents=True, mode=0o700)
        self.journal = JournalWriter(self.run / f"live_transcript.journal.v{self.contract_version}.jsonl")
        started = {"session_id": self.session_id,
                   "capture_index": self.request["capture_index"]}
        if self.strategy_version == 3:
            started["asr_strategy_id"] = "B3"
            started["final_asr_model_id"] = self.request["final_asr"]["model_id"]
            started["final_asset_lock_sha256"] = self.final_asset_lock_sha256
            started["nearline_review"] = self.review_enabled
        item = self.journal.append("started", started)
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
        if start < self.pcm.start or end > self.pcm.end:
            raise LiveSessionError("LIVE_OVERLOADED")
        limit = self.config.max_segment_ms * 16
        while end - start > limit:
            cut = (bounded_quiet_cut(self.pcm.read(start, end), start, limit)
                   if self.strategy_version == 3 else start + limit)
            self._submit(start, cut)
            start = cut
        self.source_seq += 1
        text = self.final_asr.decode(self.pcm.read(start, end))
        self._nemo_poll()
        segments = []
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
            if self.review_enabled:
                for segment in segments:
                    segment['text'] = segment['raw_asr_text']
                    segment['text_revision'] = 0
                    self.recent_segments[segment['segment_id']] = segment
                self._commit_hotwords(segments)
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
        preview_text = self.preview.end_segment()
        if self.review_enabled and segments:
            self._propose_nearline(segments, preview_text)
            self._poll_review()
        self.pcm.release_before(max(self.pcm.start, min(self.pcm.end, end - 40000 if self.review_enabled else end - 8000)))

    def _propose_nearline(self, segments, preview_text):
        if not self.review_llama.is_file() or not self.review_model.is_file():
            self.last_segment = segments[-1]
            return
        if self.review_ranker is None:
            from boundary_lexical import LexicalRanker
            self.review_ranker = LexicalRanker()
        proposals = []
        if self.pending_preview:
            prior, alternative = self.pending_preview
            for candidate in intra_candidates(prior, alternative, self.review_ranker):
                candidate['right_context'] = (candidate['right_context'] +
                    comparable(segments[0]['raw_asr_text'])[:12])[:24]
                proposals.append(candidate)
        self.pending_preview = (segments[0], preview_text) if len(segments) == 1 and preview_text else None
        previous = self.last_segment
        current = segments[0]
        if previous and previous['canonical_sample_end'] == current['canonical_sample_start']:
            seam = previous['canonical_sample_end']
            bucket = seam // (60 * 16000)
            left_tail = comparable(previous['text'])[-1:]
            risk_kind = 'bound_word' if self.review_ranker.likely_bound_final(left_tail) else 'asr_disagreement'
            used = self.seam_buckets.get(bucket, {})
            if (used.get(risk_kind, 0) < (2 if risk_kind == 'bound_word' else 1) and
                    seam_risk(previous['text'], current['text'], preview_text, self.review_ranker) and
                    self.pcm.start <= seam - 32000 and self.pcm.end >= seam + 40000):
                self.seam_buckets.setdefault(bucket, {})[risk_kind] = used.get(risk_kind, 0) + 1
                self.review_metrics['seams_decoded'] += 1
                # Keep journal numbers integral: JS JSON replay must hash the
                # same canonical bytes as Python even at exact-second cuts.
                self.review_metrics['reviewed_cut_ms'].append(seam // 16)
                decodes = [self.final_asr.decode(self.pcm.read(seam - 32000, seam + 32000)),
                           self.final_asr.decode(self.pcm.read(seam - 24000, seam + 40000))]
                candidate = seam_candidate(previous, current, decodes, self.review_ranker,
                                           hard_cut_samples=self.config.max_segment_ms * 16)
                if candidate:
                    proposals.append(candidate)
        self.last_segment = segments[-1]
        self.review_metrics['candidates'] += len(proposals)
        for candidate in proposals:
            direct = strong_acoustic_choice(candidate)
            if direct and self._commit_review(candidate, direct):
                continue
            if len(self.review_pending) < 8:
                self.review_pending.append(candidate)

    def _commit_hotwords(self, segments):
        if not self.hotwords.pairs:
            return
        edits = []
        for segment in segments:
            original = segment['text']
            revised, _ = self.hotwords.apply(original)
            if revised != original:
                edits.append({'segment_id': segment['segment_id'],
                    'previous_revision': segment['text_revision'],
                    'revision': segment['text_revision'] + 1,
                    'before_sha256': text_hash(original), 'text': revised})
        if not edits:
            return
        for offset in range(0, len(edits), 2):
            batch = edits[offset:offset + 2]
            payload = {'schema_version': 'live.text_revision.v1', 'edits': batch,
                       'evidence_kind': 'user_hotword', 'policy_id': 'explicit_hotwords_v1'}
            saved = self.journal.append('text_revision', payload)
            for edit in batch:
                target = self.recent_segments[edit['segment_id']]
                target['text'], target['text_revision'] = edit['text'], edit['revision']
            self._emit('text_revision', edits=batch, evidence_kind='user_hotword',
                       policy_id='explicit_hotwords_v1', journal_seq=saved['seq'],
                       journal_hash=saved['entry_hash'])
            self.review_metrics['text_revisions'] += len(batch)

    def _commit_review(self, candidate, choice):
        edits = chosen_edits(candidate, choice, self.recent_segments)
        if not edits:
            return False
        # A later acoustic/context review must not undo the user's explicit
        # spelling rule. Keep the raw observation in the original final event.
        if getattr(self, 'hotwords', None) and self.hotwords.pairs:
            for edit in edits:
                edit['text'] = self.hotwords.apply(edit['text'])[0]
            edits = [edit for edit in edits
                     if edit['text'] != self.recent_segments[edit['segment_id']]['text']]
            if not edits:
                return False
        payload = {'schema_version': 'live.text_revision.v1', 'edits': edits,
                   'evidence_kind': candidate['kind'], 'policy_id': 'nearline_phonetic_v1'}
        saved = self.journal.append('text_revision', payload)
        for edit in edits:
            target = self.recent_segments[edit['segment_id']]
            target['text'], target['text_revision'] = edit['text'], edit['revision']
        self._emit('text_revision', edits=edits, evidence_kind=candidate['kind'],
                   policy_id='nearline_phonetic_v1', journal_seq=saved['seq'],
                   journal_hash=saved['entry_hash'])
        self.review_metrics['text_revisions'] += 1
        return True

    def _prune_recent_review_text(self):
        """Keep only the mutable tail and candidates still awaiting a decision."""
        if not getattr(self, 'review_enabled', False):
            return
        protected = {segment_id for candidate in (*self.review_pending, *self.review_batch)
                     for segment_id in candidate['segment_ids']}
        if self.last_segment:
            protected.add(self.last_segment['segment_id'])
        if self.pending_preview:
            protected.add(self.pending_preview[0]['segment_id'])
        oldest = self.committed_end - 30 * 16000
        for segment_id, segment in list(self.recent_segments.items()):
            if (segment_id not in protected and
                    segment['canonical_sample_end'] < oldest):
                del self.recent_segments[segment_id]

    def _poll_review(self, *, wait_seconds=0, start_new=True):
        if not getattr(self, 'review_executor', None):
            return
        if self.review_future and wait_seconds > 0:
            try:
                self.review_future.result(timeout=wait_seconds)
            except Exception:
                pass
        if self.review_future and self.review_future.done():
            try:
                decisions = self.review_future.result()['choices']
            except Exception:
                decisions = {}
                self.review_metrics['model_failures'] += 1
            for index, candidate in enumerate(self.review_batch):
                code = decisions.get(str(index), 'K')
                if code == 'K' or not code.isdecimal():
                    continue
                choices = candidate['lexical_candidates']
                if int(code) >= len(choices):
                    continue
                self._commit_review(candidate, choices[int(code)]['text'])
            self.review_future = None
            self.review_batch = []
        if start_new and self.review_future is None and self.review_pending:
            self.review_batch = self.review_pending[:8]
            del self.review_pending[:8]
            self.review_future = self.review_executor.submit(choose_with_context, self.review_batch,
                llama=self.review_llama, model=self.review_model, timeout_seconds=45,
                cancel_event=self.review_cancel, threads=4, context_size=4096)
            self.review_metrics['model_calls'] += 1
        self._prune_recent_review_text()

    def audio(self, payload):
        self._poll_review()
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
        if self.active_start is not None and end - self.active_start >= self.config.max_segment_ms * 16:
            cut = (bounded_quiet_cut(self.pcm.read(self.active_start, end),
                                     self.active_start, self.config.max_segment_ms * 16)
                   if getattr(self, 'strategy_version', 1) == 3 else
                   self.active_start + self.config.max_segment_ms * 16)
            self._submit(self.active_start, cut)
            self.vad.reset()
            self.vad_epoch_start = cut
            # The input frame was offered to the old VAD before the hard cut.
            # Re-offer only its uncommitted tail to the new epoch; otherwise a
            # stop immediately after this frame can silently lose those samples.
            if cut < end:
                tail = self.pcm.read(cut, end)
                self.vad.accept_waveform(tail)
                self.active_start = cut
                self.preview_id = f"preview_{self.source_seq + 1:05d}"
                self.preview.push(tail)
        if self.active_start is None and self.vad.empty() and not speaking:
            # Silence can last an hour; keep only a short in-memory preroll.
            reserve = None
            if (getattr(self, 'review_enabled', False) and self.last_segment and
                    self.last_segment['canonical_sample_end'] -
                    self.last_segment['canonical_sample_start'] ==
                    self.config.max_segment_ms * 16 and
                    end - self.last_segment['canonical_sample_end'] <= 8 * 16000):
                reserve = self.last_segment['canonical_sample_end'] - 40000
            self.pcm.release_before(max(self.pcm.start,
                min(self.pcm.end, reserve if reserve is not None else self.pcm.end - 2 * 16000)))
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
        if getattr(self, 'contract_version', 1) == 2:
            if self.pending_preview and self.review_ranker:
                prior, alternative = self.pending_preview
                self.review_pending.extend(intra_candidates(prior, alternative, self.review_ranker))
                self.pending_preview = None
            if self.review_future:
                self._poll_review(wait_seconds=5, start_new=False)
                if self.review_future:
                    self.review_cancel.set()
                    self._poll_review(wait_seconds=3, start_new=False)
            self.review_pending.clear()
        previous_seq, previous_hash = self.journal.seq, self.journal.hash
        payload = {"reason_code": value["reason_code"], "previous_seq": previous_seq,
                   "previous_hash": previous_hash, "canonical_sample_end": self.clock.next_canonical}
        if getattr(self, 'contract_version', 1) == 2:
            payload['nearline_metrics'] = self.review_metrics
        item = self.journal.append("stopped", payload)
        self._emit("stopped", reason_code=value["reason_code"],
                   captured_ms=self.clock.next_canonical // 16,
                   journal_seq=item["seq"], journal_hash=item["entry_hash"])
        return 0

    def close(self):
        if self.review_executor:
            self.review_cancel.set()
            self.review_executor.shutdown(wait=False, cancel_futures=True)
        if self.journal:
            self.journal.close()
        self.nemo.close()
        self.preview.close()
        self.final_asr.close()


def execute(request_path: str, runtime: dict):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    if request.get("schema_version") not in ("live.session.request.v1", "live.session.request.v2",
                                              "live.session.request.v3"):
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
