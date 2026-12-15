"""Production in-memory PCM session for live microphone transcription.

The only durable content written here is confirmed text in live_journal.
Transport is framed binary stdin and bounded JSONL stdout. No PCM paths exist.
"""
from __future__ import annotations

import audioop
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import struct
import sys
from threading import Event
import time
import uuid

import numpy as np

from live_algorithm import (AlgorithmConfig, LiveB2Config, LiveB4Config, LiveB5Config, LiveB6Config,
                                LiveST1Config, LiveST2Config, LiveST2ForegroundConfig,
                                LiveST2OverlapConfig, LiveST2SuccessorConfig,
                                WholeSpanConfig, CanonicalFrameClock, LiveOverloaded,
                                PcmWindow, bounded_quiet_cut, confirmed_early_speaker_turn,
                                confirmed_group, speaker_evidence,
                                vad_absolute_range, verified_split_group)
from live_asr import ParaformerPreview, SenseVoiceFinal
from live_asr_models import MODEL_FILES, OfflineFinalASR, LocalASRError, verify_candidate_assets
from live_journal import JournalWriter
from live_nearline import chosen_edits, intra_candidates, seam_candidate, seam_risk, strong_acoustic_choice, text_hash
from live_context_review import propose_revision, propose_local_seam_revision, speaker_gate
from live_hotwords import ExactHotwords, HotwordConfigError
from boundary_lexical import comparable
from live_boundary_review import choose_with_context
from live_nemotron import LiveNemotron
from live_speaker_turn import SpeakerTurnTracker, TurnPolicy
from live_aligner_client import LiveAlignerClient, LiveAlignerError
from live_word_attribution import (align_text_bytes, attribute_words, split_source_spans,
                                  refine_bilateral_overlap_seams,
                                  validate_span_edit, rebase_edge_spans,
                                  rebase_edge_spans_with_tokens,
                                  recover_rebased_edge_acoustic,
                                  is_monotonic_speaker_refinement, refine_unknown_spans)
from live_foreground_review import (PyannoteForegroundClient, needs_right_context_retry,
                                    propose_foreground_spans)
from live_overlap_text_review import propose_clean_word_substitutions
from live_successor_tail_review import propose_successor_tail_spans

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
    if magic != MAGIC or version != 1 or reserved or kind not in (1, 2, 3, 4) or length > (MAX_AUDIO if kind == 2 else MAX_CONTROL):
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


class LiveReusableResources:
    """Loaded, session-independent models owned by one reusable live worker."""

    def __init__(self, session, identity):
        self.identity = identity
        self.final_asr = session.final_asr
        self.overlap_asr = session.overlap_asr
        self.preview = session.preview
        self.nemo = session.nemo
        self.review_ranker = session.review_ranker
        self.foreground_client = session.foreground_client
        self.final_asset_lock_sha256 = getattr(session, 'final_asset_lock_sha256', None)
        self.overlap_asr_asset_lock_sha256 = getattr(session, 'overlap_asr_asset_lock_sha256', None)

    def close(self):
        for value in (self.foreground_client, self.nemo, self.preview,
                      self.final_asr, self.overlap_asr):
            if value is not None:
                value.close()


class LiveSession:
    def __init__(self, request: dict, runtime: dict, shared: LiveReusableResources | None = None):
        self.request = request
        self.strategy_version = (8 if request.get('schema_version') == 'live.session.request.v8' else
                                 7 if request.get('schema_version') == 'live.session.request.v7' else
                                 6 if request.get('schema_version') == 'live.session.request.v6' else
                                 5 if request.get('schema_version') == 'live.session.request.v5' else
                                 4 if request.get('schema_version') == 'live.session.request.v4' else
                                 3 if request.get('schema_version') == 'live.session.request.v3' else
                                 2 if request.get('schema_version') == 'live.session.request.v2' else 1)
        # B3-B6 are opt-in requests, but preserve the v2 event/journal schema.
        self.contract_version = 3 if self.strategy_version == 8 else min(self.strategy_version, 2)
        self.session_id = request["session_id"]
        self.run = safe_run_path(Path(request["managed_data_root"]), request["job_id"], request["run_id"])
        self.foreground_enabled = (self.strategy_version == 8 and
            request.get('foreground_review_policy') == 'pyannote_word_owner_v2')
        self.overlap_turn_enabled = (self.foreground_enabled and
            request.get('overlap_turn_refinement_policy') ==
            'bounded_bilateral_lexical_seam_v1')
        self.successor_tail_enabled = (self.overlap_turn_enabled and
            request.get('successor_tail_review_policy') ==
            'bounded_successor_posterior_tail_v1')
        if (request.get('successor_tail_review_policy') is not None and
                not self.successor_tail_enabled):
            raise LiveSessionError('LIVE_PROTOCOL_INVALID')
        if (request.get('overlap_turn_refinement_policy') is not None and
                not self.overlap_turn_enabled):
            raise LiveSessionError('LIVE_PROTOCOL_INVALID')
        if (request.get('overlap_text_review_policy') is not None and
                (not self.overlap_turn_enabled or request['overlap_text_review_policy'] !=
                 'dual_redecode_clean_word_v1')):
            raise LiveSessionError('LIVE_PROTOCOL_INVALID')
        if (request.get('foreground_review_policy') is not None and
                not self.foreground_enabled):
            raise LiveSessionError('LIVE_PROTOCOL_INVALID')
        self.config = (replace(LiveST2SuccessorConfig() if self.successor_tail_enabled else
                               LiveST2OverlapConfig() if self.overlap_turn_enabled else
                               LiveST2ForegroundConfig() if self.foreground_enabled else LiveST2Config(),
                               right_context_frames=request.get('right_context_frames', 1))
                       if self.strategy_version == 8 else
                       replace(LiveST1Config(), right_context_frames=request.get('right_context_frames', 1))
                       if self.strategy_version == 7 else
                       LiveB6Config() if self.strategy_version == 6 else
                       LiveB5Config() if self.strategy_version == 5 else
                       LiveB4Config() if self.strategy_version == 4 else
                       WholeSpanConfig() if self.strategy_version == 3 else
                       LiveB2Config() if self.strategy_version == 2 else AlgorithmConfig())
        if (request.get("algorithm_config_sha256") != self.config.digest() or
            request.get("asr_strategy_id") != ('ST2' if self.strategy_version == 8 else
                                               'ST1' if self.strategy_version == 7 else
                                               'B6' if self.strategy_version == 6 else
                                               'B5' if self.strategy_version == 5 else
                                               'B4' if self.strategy_version == 4 else
                                               'B3' if self.strategy_version == 3 else
                                               'B2' if self.strategy_version == 2 else 'B1')):
            raise LiveSessionError("ENGINE_INCOMPATIBLE")
        self.context_right_seconds = request.get('context_right_seconds', 0)
        if self.strategy_version in (7, 8) and (type(self.config.right_context_frames) is not int or
                                            self.config.right_context_frames not in (1, 2, 4, 8)):
            raise LiveSessionError('LIVE_PROTOCOL_INVALID')
        if ((self.strategy_version in (4, 5, 6, 7, 8) and
             (type(self.context_right_seconds) is not int or self.context_right_seconds not in (1, 2, 3))) or
            (self.strategy_version not in (4, 5, 6, 7, 8) and self.context_right_seconds != 0)):
            raise LiveSessionError('LIVE_PROTOCOL_INVALID')
        if self.strategy_version in (5, 6, 7, 8) and self.context_right_seconds != 2:
            raise LiveSessionError('LIVE_PROTOCOL_INVALID')
        if not 0 < request.get("remaining_capture_ms", 0) <= 3_600_000:
            raise LiveSessionError("LIVE_DURATION_LIMIT")
        if self.strategy_version not in (2, 4, 5, 6, 7, 8) and request.get('hotword_corrections'):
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
        self.model_identity = (self.strategy_version, self.config.digest(),
            str(model.resolve()), str(preview_dir.resolve()),
            runtime.get('asset_binding_sha256'), runtime.get('asset_manifest_sha256'),
            runtime.get('foreground_model_dir'), runtime.get('overlap_asr_model_dir'))
        if shared is not None and shared.identity != self.model_identity:
            raise LiveSessionError('ENGINE_INCOMPATIBLE')
        self.shared = shared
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
        if shared is not None:
            self.final_asr = shared.final_asr
            if self.strategy_version == 3:
                self.final_asset_lock_sha256 = shared.final_asset_lock_sha256
        elif self.strategy_version == 3:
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
        self.overlap_asr = None
        self.overlap_executor = None
        self.overlap_job = None
        self.overlap_text_buckets = {}
        self.overlap_text_metrics = {'reviewed': 0, 'revised': 0, 'decode_ms': 0,
                                     'skipped_budget': 0, 'skipped_busy': 0,
                                     'skipped_stale': 0, 'failed': 0, 'reviews': []}
        self.successor_tail_metrics = {'eligible_pairs': 0, 'revised': 0,
                                       'abstained': 0}
        if shared is not None:
            self.overlap_asr = shared.overlap_asr
            self.overlap_asr_asset_lock_sha256 = shared.overlap_asr_asset_lock_sha256
        elif self.overlap_turn_enabled:
            candidate = Path(runtime.get('overlap_asr_model_dir', ''))
            if not candidate.is_absolute() or not candidate.is_dir():
                raise LiveSessionError('MODEL_NOT_READY')
            try:
                self.overlap_asr_asset_lock_sha256 = verify_candidate_assets(
                    'qwen3-asr-0.6b-int8', candidate)
                self.overlap_asr = OfflineFinalASR('qwen3-asr-0.6b-int8', candidate,
                                                    threads=threads, max_seconds=8)
            except LocalASRError as error:
                raise LiveSessionError('MODEL_NOT_READY') from error
        if self.overlap_turn_enabled:
            self.overlap_executor = ThreadPoolExecutor(max_workers=1,
                thread_name_prefix='live-overlap-asr')
        if shared is not None:
            self.preview = shared.preview
            self.preview.reset_stream()
            self.nemo = shared.nemo
            self.nemo.reset_stream()
        else:
            self.preview = ParaformerPreview(preview_dir, threads)
            self.nemo = LiveNemotron(nemo_library(runtime), model / "speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf",
                                     right_context_frames=self.config.right_context_frames if self.strategy_version in (7, 8) else None)
        self.turn_tracker = (SpeakerTurnTracker(self.nemo.frame_seconds,
            TurnPolicy(speaker_on=self.config.speaker_on, speaker_off=self.config.speaker_off,
                       margin=self.config.speaker_margin, candidate_min_ms=self.config.candidate_min_ms,
                       confirm_min_ms=self.config.confirm_min_ms, max_retro_ms=self.config.max_retro_ms,
                       max_pending_ms=self.config.max_pending_ms)) if self.strategy_version in (7, 8) else None)
        self.turn_shadow = None
        self.turn_shadow_pending = None
        self.turn_recent_runs = deque()
        self.turn_confirmed = deque()
        self.span_client = None
        self.span_worker_command = runtime.get('desktop_worker_command')
        self.span_model_path = model / 'aligner-qwen3-0.6b'
        self.span_executor = None
        self.span_job = None
        self.span_buckets = {}
        self.direct_span_buckets = {}
        self.span_reviewed_candidates = set()
        self.previous_span_segments = []
        self.timed_source_tokens = {}
        self.timed_source_order = deque()
        self.span_candidate_by_source = {}
        self.span_text_by_source = {}
        self.span_acoustic_by_source = {}
        self.pending_tail_refresh = deque()
        self.span_metrics = {'queued': 0, 'published': 0, 'alignment_failed': 0,
                             'skipped_budget': 0, 'skipped_busy': 0,
                             'skipped_stale_text': 0, 'skipped_unavailable': 0,
                             'mixed_source_reviews': 0, 'direct_budget_skips': 0,
                             'fallback_budget_skips': 0, 'cold_fallback_skipped': 0,
                             'text_rebases': 0, 'edge_acoustic_relabels': 0,
                             'tail_refreshes': 0, 'revised_refresh_enqueued': 0,
                             'revised_refresh_attempts': 0,
                             'revised_refresh_no_tokens': 0,
                             'revised_refresh_projection_unavailable': 0,
                             'revised_refresh_no_promotion': 0,
                             'revised_refresh_invalid': 0,
                             'model_load_ms': 0, 'alignment_ms': [],
                             'focus_attempts': 0, 'focus_accepted': 0,
                             'asr_timestamps_used': 0, 'fallback_alignment_used': 0}
        self.foreground_executor = None
        self.foreground_cancel = Event()
        self.foreground_client = shared.foreground_client if shared is not None else None
        self.foreground_job = None
        self.foreground_buckets = {}
        self.foreground_deferred = deque()
        self.foreground_deferred_keys = set()
        self.foreground_diagnostics = None
        self.foreground_worker_command = runtime.get('foreground_worker_command')
        self.foreground_model_dir = Path(runtime.get('foreground_model_dir', ''))
        self.foreground_metrics = {'queued': 0, 'reviewed': 0,
                                   'words_reassigned': 0, 'failed': 0,
                                   'skipped_busy': 0, 'skipped_budget': 0,
                                   'skipped_pcm': 0, 'review_ms': []}
        if self.foreground_enabled:
            if (not isinstance(self.foreground_worker_command, list) or
                    len(self.foreground_worker_command) not in (1, 2) or
                    not all(isinstance(value, str) for value in self.foreground_worker_command) or
                    not Path(self.foreground_worker_command[0]).is_file() or
                    (len(self.foreground_worker_command) == 2 and
                     not Path(self.foreground_worker_command[1]).is_file()) or
                    not (self.foreground_model_dir / 'config.yaml').is_file()):
                raise LiveSessionError('MODEL_NOT_READY')
            self.foreground_executor = ThreadPoolExecutor(max_workers=1,
                thread_name_prefix='live-foreground')
        if self.strategy_version == 8:
            self.span_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='live-align')
        self.event_seq = 0
        self.journal = None
        self.clock = CanonicalFrameClock()
        self.resampler = StatefulResampler()
        self.pcm = PcmWindow(self.config.pcm_limit_samples)
        self.pcm_guard_events = 0
        self.pcm_guard_released_samples = 0
        self.pcm_proactive_events = 0
        self.pcm_proactive_released_samples = 0
        self.pcm_peak_retained_samples = 0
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
        self.review_ranker = shared.review_ranker if shared is not None else None
        self.review_pending = []
        self.review_future = None
        self.review_batch = []
        self.review_enabled = (self.strategy_version in (2, 4, 5, 6, 7, 8) or
                               self.strategy_version == 3 and request.get('nearline_review') is True)
        self.review_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='live-nearline') if self.review_enabled else None
        self.review_cancel = Event()
        self.review_llama = Path(runtime.get('llama_path', ''))
        self.review_model = model / 'summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
        if self.strategy_version == 3 and self.review_enabled and (
                not self.review_llama.is_file() or not self.review_model.is_file()):
            raise LiveSessionError("MODEL_NOT_READY")
        self.seam_buckets = {}
        self.context_pending = None
        self.context_buckets = {}
        self.context_extra_buckets = {}
        self.context_speaker_locked_unknown = set()
        self.review_metrics = {'seams_decoded': 0, 'reviewed_cut_ms': [],
                               'candidates': 0, 'model_calls': 0,
                               'model_failures': 0, 'text_revisions': 0,
                               'context_windows': 0, 'context_decode_ms': 0,
                               'context_revisions': 0, 'context_skipped': 0,
                               'context_uncertain_right_windows': 0,
                               'context_uncertain_right_revisions': 0,
                               'context_unknown_speaker_locks': 0}
        if self.strategy_version in (6, 7, 8):
            self.review_metrics['speaker_tail_guarded'] = 0

    def _emit(self, kind, **fields):
        self.event_seq += 1
        emit(self.session_id, self.event_seq, kind, version=self.contract_version, **fields)

    def ready(self):
        # The generic word list and pronunciations must be ready before the
        # microphone begins sending frames. Cold initialization during a
        # segment submission would block the live audio consumer.
        warm_lexicon = (self.review_enabled and self.review_llama.is_file() and
                        self.review_model.is_file())
        if warm_lexicon and self.review_ranker is None and self.foreground_enabled and self.foreground_client is None:
            # Foreground worker startup is already a long preparation step.
            # Prepare the independent lexicon in parallel, then join before
            # emitting ready. Neither job runs while capture is active.
            from boundary_lexical import LexicalRanker
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix='live-lexicon') as pool:
                future = pool.submit(LexicalRanker)
                self._start_foreground_client()
                self.review_ranker = future.result()
        else:
            if warm_lexicon and self.review_ranker is None:
                from boundary_lexical import LexicalRanker
                self.review_ranker = LexicalRanker()
            if self.foreground_enabled and self.foreground_client is None:
                # A cold frozen worker could miss the first minutes of speech.
                self._start_foreground_client()
        fields = {"algorithm_config_sha256": self.config.digest()}
        if self.strategy_version == 3:
            fields["asr_strategy_id"] = "B3"
            fields["final_asr_model_id"] = self.request["final_asr"]["model_id"]
            fields["final_asset_lock_sha256"] = self.final_asset_lock_sha256
        elif self.strategy_version in (4, 5, 6, 7, 8):
            fields["asr_strategy_id"] = ('ST2' if self.strategy_version == 8 else
                                          'ST1' if self.strategy_version == 7 else f"B{self.strategy_version}")
            fields["context_right_seconds"] = self.context_right_seconds
            if self.strategy_version in (7, 8):
                fields['right_context_frames'] = self.config.right_context_frames
        self._emit("ready", **fields)

    def start(self, value):
        if (self.started or not isinstance(value, dict) or
                set(value) not in ({'session_id'}, {'session_id', 'hotword_corrections'}) or
                value.get('session_id') != self.session_id or self.run.exists()):
            raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        if 'hotword_corrections' in value:
            if self.strategy_version not in (2, 4, 5, 6, 7, 8) and value['hotword_corrections']:
                raise LiveSessionError('LIVE_PROTOCOL_INVALID')
            try:
                self.hotwords = ExactHotwords(value['hotword_corrections'])
            except (HotwordConfigError, TypeError, ValueError) as error:
                raise LiveSessionError('LIVE_PROTOCOL_INVALID') from error
            self.request['hotword_corrections'] = value['hotword_corrections']
        self.run.mkdir(parents=True, mode=0o700)
        if getattr(self, 'turn_tracker', None):
            self.turn_shadow = (self.run / 'speaker_turn_shadow.v1.jsonl').open('w', encoding='utf-8')
        self.journal = JournalWriter(self.run / f"live_transcript.journal.v{self.contract_version}.jsonl")
        if self.foreground_enabled:
            path = self.run / 'foreground_review_diagnostics.v1.jsonl'
            self.foreground_diagnostics = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8')
        started = {"session_id": self.session_id,
                   "capture_index": self.request["capture_index"]}
        if self.strategy_version == 3:
            started["asr_strategy_id"] = "B3"
            started["final_asr_model_id"] = self.request["final_asr"]["model_id"]
            started["final_asset_lock_sha256"] = self.final_asset_lock_sha256
            started["nearline_review"] = self.review_enabled
        elif self.strategy_version in (4, 5, 6, 7, 8):
            started["asr_strategy_id"] = ('ST2' if self.strategy_version == 8 else
                                           'ST1' if self.strategy_version == 7 else f"B{self.strategy_version}")
            started["context_right_seconds"] = self.context_right_seconds
            if self.strategy_version in (7, 8):
                started['right_context_frames'] = self.config.right_context_frames
        item = self.journal.append("started", started)
        self.started = True
        self._emit("started", journal_seq=item["seq"], journal_hash=item["entry_hash"])

    def _start_foreground_client(self):
        client = PyannoteForegroundClient(
            self.foreground_worker_command, self.foreground_model_dir, self.foreground_cancel)
        if self.foreground_cancel.is_set():
            client.close()
        else:
            self.foreground_client = client

    def _run_foreground_review(self, pcm, start):
        if self.foreground_client is None:
            raise RuntimeError('FOREGROUND_MODEL_NOT_READY')
        return self.foreground_client.review(pcm, start)

    def _nemo_poll(self, finish=False):
        old = self.nemo.next_frame
        missing, fresh = self.nemo.finish() if finish else self.nemo.poll()
        if missing:
            self.evidence_gaps.append((round(old * self.nemo.frame_seconds * 16000),
                                       round((old + missing) * self.nemo.frame_seconds * 16000)))
        self.frames.extend(fresh)
        if self.turn_tracker:
            for index, probabilities in fresh:
                runs, events = self.turn_tracker.update(index, probabilities)
                for run in runs:
                    self._write_shadow_run(run)
                    self.turn_recent_runs.append(run)
                for event in events:
                    self.turn_shadow.write(json.dumps({'record_kind': 'transition', **event}, ensure_ascii=False) + '\n')
                    if event['kind'] == 'confirmed':
                        self.turn_confirmed.append(event)
                    if self.strategy_version == 8:
                        if event['kind'] == 'candidate':
                            self._emit('speaker_turn_pending',
                                sample_start=event['sample_start'])
                        elif event['kind'] in ('confirmed', 'returned', 'expired', 'gap'):
                            self._emit('speaker_turn_resolved',
                                resolution=event['kind'],
                                sample_start=event['sample_start'])
            if missing:
                self.turn_shadow.write(json.dumps({'kind': 'missing_frames', 'count': missing}) + '\n')
            horizon = max(0, self.clock.next_canonical - 17*16000)
            while self.turn_recent_runs and self.turn_recent_runs[0]['sample_end'] < horizon:
                self.turn_recent_runs.popleft()
            while self.turn_confirmed and self.turn_confirmed[0]['sample_end'] < horizon:
                self.turn_confirmed.popleft()
            self._refresh_recent_tails(fresh)
        if fresh and self.journal:
            self._revise_speakers()
        while self.frames and round(self.frames[0][0] * self.nemo.frame_seconds * 16000) < self.pcm.start:
            self.frames.popleft()
        if getattr(self, 'foreground_enabled', False):
            self._poll_foreground_review()
            self._try_deferred_foreground_review()

    def _write_shadow_run(self, run):
        pending = self.turn_shadow_pending
        if (pending and pending['sample_end'] == run['sample_start'] and
                all(pending[key] == run[key] for key in
                    ('speaker_status', 'speaker_ids', 'evidence_complete', 'reason'))):
            pending['sample_end'] = run['sample_end']
            return
        if pending:
            self.turn_shadow.write(json.dumps({'kind': 'run', **pending}, ensure_ascii=False) + '\n')
        self.turn_shadow_pending = run.copy()

    def _revise_speakers(self):
        current_end = self.clock.next_canonical
        retained = deque()
        for item in self.pending_speaker_revisions:
            if (item['segment_id'] in self.context_speaker_locked_unknown or
                    self.recent_segments.get(item['segment_id'], {}).get('speaker_spans')):
                continue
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

    def _refresh_recent_tails(self, fresh):
        if self.strategy_version != 8 or not fresh or not self.pending_tail_refresh:
            return
        latest = (fresh[-1][0] + 1) * self.turn_tracker.frame_samples
        pending = deque()
        for item in self.pending_tail_refresh:
            parts = [self.recent_segments.get(identifier) for identifier in item['ids']]
            revised = (len(parts) == 1 and parts[0] is not None and
                       parts[0]['text'] != parts[0].get('raw_asr_text', parts[0]['text']))
            horizon = 2 * 16000
            if self.clock.next_canonical > item['end'] + horizon:
                continue
            if latest < item.get('ready_sample', item['end']):
                pending.append(item)
                continue
            if revised and latest < item.get('next_attempt_sample', 0):
                pending.append(item)
                continue
            if self.span_job:
                pending.append(item)
            elif (not self.span_job and all(part is not None and part.get('speaker_spans')
                        for part in parts)):
                if revised:
                    self._refresh_revised_source_spans(parts[0])
                    # Nemo may deliver a short overlapping turn after the
                    # first successful refresh. Recheck at most every 400 ms
                    # while this revised source remains in bounded memory.
                    item['next_attempt_sample'] = latest + 400 * 16
                    pending.append(item)
                else:
                    self._schedule_span_review(parts, item['start'], item['end'],
                                               force_direct=True, refine_only=True)
        self.pending_tail_refresh = pending

    def _refresh_revised_source_spans(self, target):
        """Recheck raw ASR token times after a bounded edge text revision."""
        self.span_metrics['revised_refresh_attempts'] += 1
        tokens = self.timed_source_tokens.get(target['segment_id'], [])
        if not tokens or not target.get('speaker_spans'):
            self.span_metrics['revised_refresh_no_tokens'] += 1
            return False
        raw = target['raw_asr_text']
        runs = list(self.turn_recent_runs) + self.turn_tracker.snapshot()
        try:
            original = attribute_words(raw, tokens, runs, merge=False,
                turn_boundaries=tuple(event['sample_start'] for event in self.turn_confirmed
                                      if target['canonical_sample_start'] <= event['sample_start'] <
                                      target['canonical_sample_end']),
                boundary_guard_ms=self.config.boundary_guard_ms,
                group_short_asr_tokens=True,
                same_speaker_bridge_ms=self.config.same_speaker_bridge_ms)
            projected = rebase_edge_spans_with_tokens(
                raw, target['text'], original, tokens,
                target['canonical_sample_start'], target['canonical_sample_end'],
                compact=False)
            if projected is None:
                self.span_metrics['revised_refresh_projection_unavailable'] += 1
                return False
            refined = refine_unknown_spans(target['speaker_spans'], projected)
            if refined is None:
                self.span_metrics['revised_refresh_no_promotion'] += 1
                return False
            edit = {'segment_id': target['segment_id'],
                    'previous_revision': target.get('speaker_span_revision', 0),
                    'revision': target.get('speaker_span_revision', 0) + 1,
                    'base_text_revision': target['text_revision'],
                    'base_text_sha256': text_hash(target['text']), 'spans': refined}
            validate_span_edit(target, edit)
        except ValueError:
            self.span_metrics['revised_refresh_invalid'] += 1
            return False
        payload = {'schema_version': 'live.speaker_span_revision.v1',
                   'policy_id': 'acoustic_raw_token_refresh_v1', 'edits': [edit]}
        saved = self.journal.append('speaker_span_revision', payload)
        target['speaker_spans'] = refined
        target['speaker_span_revision'] = edit['revision']
        self._emit('speaker_span_revision', edits=[edit], policy_id=payload['policy_id'],
                   journal_seq=saved['seq'], journal_hash=saved['entry_hash'])
        self.span_metrics['tail_refreshes'] += 1
        self.span_metrics['published'] += 1
        return True

    def _schedule_span_review(self, segments, start, end, asr_tokens=None,
                              *, force_direct=False, refine_only=False):
        """Copy at most eight seconds before PCM release; never block capture."""
        if self.strategy_version != 8 or not segments:
            return
        candidates = ([{'sample_start': start, 'kind': 'tail_refresh'}] if force_direct else
                      [event for event in self.turn_confirmed
                       if start <= event['sample_start'] < end and
                       event['sample_start'] not in self.span_reviewed_candidates])
        selected = segments
        if not force_direct and not candidates and self.previous_span_segments:
            # A confirmed turn can arrive after the earlier ASR final. Review
            # the adjacent source pair only when both unchanged texts and all
            # original PCM still fit the same eight-second evidence budget.
            left, right = self.previous_span_segments[-1], segments[0]
            seam = left['canonical_sample_end']
            if seam == right['canonical_sample_start']:
                cross = [event for event in self.turn_confirmed
                         if (abs(event['sample_start'] - seam) <= self.config.max_retro_ms * 16 and
                             left['canonical_sample_start'] <= event['sample_start'] < right['canonical_sample_end'] and
                             event['sample_start'] not in self.span_reviewed_candidates)]
                if cross:
                    candidates = cross
                    selected = [left, right]
                    start, end = left['canonical_sample_start'], right['canonical_sample_end']
        mixed_source = False
        if (not force_direct and not candidates and selected is segments and asr_tokens and
                any(part['speaker_status'] in ('unknown', 'overlap') for part in segments)):
            candidates = [{'sample_start': start, 'kind': 'mixed_source'}]
            mixed_source = True
        if not candidates:
            return
        if self.span_job is not None:
            self.span_metrics['skipped_busy'] += len(candidates)
            return
        if len(selected) > 2:
            self.span_metrics['skipped_unavailable'] += len(candidates)
            return
        copies = [dict(self.recent_segments[part['segment_id']]) for part in selected]
        text = ''.join(part['text'] for part in copies)
        if not text or len(text) > 1000:
            self.span_metrics['skipped_unavailable'] += len(candidates)
            return
        runs = list(self.turn_recent_runs) + self.turn_tracker.snapshot()
        direct_tokens = None
        relative_tokens = asr_tokens is not None and selected is segments
        candidate_tokens = (asr_tokens if relative_tokens else
            [token for part in selected for token in self.timed_source_tokens.get(part['segment_id'], [])]
            if all(part['segment_id'] in self.timed_source_tokens for part in selected) else None)
        if candidate_tokens:
            try:
                direct_tokens = ([{**token, 'sample_start': token['sample_start'] + start,
                                   'sample_end': token['sample_end'] + start} for token in candidate_tokens]
                                 if relative_tokens else candidate_tokens)
                align_text_bytes(text, direct_tokens)
            except ValueError:
                direct_tokens = None
        if (mixed_source or force_direct) and direct_tokens is None:
            self.span_metrics['skipped_unavailable'] += 1
            return
        if (direct_tokens is None and self.span_client is None and
                not self.config.allow_cold_aligner_fallback):
            self.span_metrics['cold_fallback_skipped'] += len(candidates)
            return
        if direct_tokens is None and (end-start > 8*16000 or start < self.pcm.start):
            self.span_metrics['skipped_unavailable'] += len(candidates)
            return
        if direct_tokens is None and (not self.span_worker_command or
                                      not self.span_model_path.is_dir()):
            self.span_metrics['skipped_unavailable'] += len(candidates)
            return
        bucket = start // (60*16000)
        counters = self.direct_span_buckets if direct_tokens is not None else self.span_buckets
        limit = (self.config.max_direct_alignment_events_per_minute if direct_tokens is not None
                 else self.config.max_alignment_candidates_per_minute)
        if not force_direct and counters.get(bucket, 0) >= limit:
            self.span_metrics['skipped_budget'] += len(candidates)
            self.span_metrics['direct_budget_skips' if direct_tokens is not None else
                              'fallback_budget_skips'] += len(candidates)
            return
        if not force_direct:
            counters[bucket] = counters.get(bucket, 0) + 1
            self.span_reviewed_candidates.update(event['sample_start'] for event in candidates)
        else:
            self.span_metrics['tail_refreshes'] += 1
        if mixed_source:
            self.span_metrics['mixed_source_reviews'] += 1
        if direct_tokens is not None:
            from concurrent.futures import Future
            future = Future()
            future.set_result((direct_tokens, False, False))
            self.span_metrics['asr_timestamps_used'] += 1
        else:
            pcm = self.pcm.read(start, end)
            future = self.span_executor.submit(self._align_with_focus,
                pcm, text, start, copies, candidates[0]['sample_start'])
            self.span_metrics['fallback_alignment_used'] += 1
        self.span_job = {'future': future,
                         'segments': copies, 'text': text, 'runs': runs, 'start': start,
                         'candidate': candidates[0]['sample_start'], 'queued_at': time.monotonic(),
                         'refine_only': refine_only,
                         'turn_boundaries': tuple(event['sample_start'] for event in self.turn_confirmed
                                                  if start <= event['sample_start'] < end),
                         'asr_timestamps': direct_tokens is not None}
        self.span_metrics['queued'] += 1
        if direct_tokens is not None:
            self._poll_span_review()

    def _schedule_foreground_review(self, parts, runs, *, window=None, retry=False):
        if not getattr(self, 'foreground_enabled', False):
            return
        candidates = [(part['segment_id'], span) for part in parts
                      for span in part.get('speaker_spans', [])
                      if span['speaker_status'] in ('overlap', 'unknown')]
        if not any(span['speaker_status'] == 'overlap' for _, span in candidates):
            return
        def record(decision, **detail):
            for segment_id, span in candidates:
                self._foreground_log({'stage': 'schedule', 'decision': decision,
                    'segment_id': segment_id,
                    'start_ms': span['canonical_sample_start'] // 16,
                    'end_ms': span['canonical_sample_end'] // 16,
                    'initial_status': span['speaker_status'], **detail})
        if self.foreground_job is not None:
            self.foreground_metrics['skipped_busy'] += 1
            record('skipped_busy')
            return
        end = (window[1] if window else max(part['canonical_sample_end'] for part in parts))
        start = (window[0] if window else end - 10 * 16000)
        if start < self.pcm.start or end > self.pcm.end:
            self.foreground_metrics['skipped_pcm'] += 1
            record('skipped_pcm', available_start_ms=self.pcm.start // 16,
                   available_end_ms=self.pcm.end // 16)
            return
        bucket = end // (60 * 16000)
        if self.foreground_buckets.get(bucket, 0) >= self.config.foreground_reviews_per_minute:
            self.foreground_metrics['skipped_budget'] += 1
            record('skipped_budget', bucket=bucket)
            return
        self.foreground_buckets[bucket] = self.foreground_buckets.get(bucket, 0) + 1
        pcm = self.pcm.read(start, end).copy()
        future = self.foreground_executor.submit(self._run_foreground_review, pcm, start)
        self.foreground_job = {'future': future, 'parts': [dict(part) for part in parts],
                               'runs': [dict(run) for run in runs],
                               'queued_at': time.monotonic(), 'window_end': end,
                               'retry': retry}
        self.foreground_metrics['queued'] += 1
        record('queued_retry' if retry else 'queued',
               window_start_ms=start // 16, window_end_ms=end // 16)

    def _try_deferred_foreground_review(self):
        if self.foreground_job is not None or not self.foreground_deferred:
            return
        item = self.foreground_deferred[0]
        if self.pcm.end < item['ready_sample']:
            return
        self.foreground_deferred.popleft()
        self.foreground_deferred_keys.discard(item['key'])
        end = item['ready_sample']
        start = end - 8 * 16000
        target = self.recent_segments.get(item['segment_id'])
        if target is None or target['text_revision'] != item['text_revision']:
            self._foreground_log({'stage': 'retry', 'decision': 'stale_source',
                'segment_id': item['segment_id'], 'start_ms': item['start_ms'], 'end_ms': item['end_ms']})
            return
        runs = list(self.turn_recent_runs) + self.turn_tracker.snapshot()
        self._schedule_foreground_review([target], runs, window=(start, end), retry=True)

    def _foreground_log(self, value):
        # Private, content-free diagnostics. Never include PCM, transcript text,
        # model probabilities or embeddings in this file.
        if self.foreground_diagnostics is not None:
            self.foreground_diagnostics.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n')
            self.foreground_diagnostics.flush()

    def _poll_foreground_review(self, *, wait_seconds=0):
        job = self.foreground_job
        if job is None:
            return
        future = job['future']
        if wait_seconds:
            try:
                future.result(timeout=wait_seconds)
            except Exception:
                pass
        if not future.done():
            return
        self.foreground_job = None
        self.foreground_metrics['review_ms'].append(
            round((time.monotonic() - job['queued_at']) * 1000))
        try:
            observation = future.result()
            self.foreground_metrics['reviewed'] += 1
            edits = []
            for original in job['parts']:
                target = self.recent_segments.get(original['segment_id'])
                if (target is None or target['text'] != original['text'] or
                        target['text_revision'] != original['text_revision'] or
                        not target.get('speaker_spans')):
                    for span in original.get('speaker_spans', []):
                        if span['speaker_status'] in ('overlap', 'unknown'):
                            self._foreground_log({'stage': 'review', 'decision': 'stale_source',
                                'segment_id': original['segment_id'],
                                'start_ms': span['canonical_sample_start'] // 16,
                                'end_ms': span['canonical_sample_end'] // 16})
                    continue
                diagnostics = []
                proposed, changed = propose_foreground_spans(
                    target['speaker_spans'], job['runs'], observation['exclusive'], diagnostics)
                for item in diagnostics:
                    self._foreground_log({'stage': 'review', 'segment_id': target['segment_id'], **item})
                    if not job['retry'] and needs_right_context_retry(item, job['window_end'] // 16):
                        key = (target['segment_id'], item['start_ms'], item['end_ms'])
                        if key not in self.foreground_deferred_keys and len(self.foreground_deferred) < 16:
                            self.foreground_deferred_keys.add(key)
                            self.foreground_deferred.append({'key': key,
                                'segment_id': target['segment_id'],
                                'text_revision': target['text_revision'],
                                'start_ms': item['start_ms'], 'end_ms': item['end_ms'],
                                'ready_sample': item['end_ms'] * 16 + 2 * 16000})
                            self._foreground_log({'stage': 'retry', 'decision': 'waiting_right_context',
                                'segment_id': target['segment_id'], 'start_ms': item['start_ms'],
                                'end_ms': item['end_ms'], 'ready_ms': item['end_ms'] + 2000})
                if not changed:
                    continue
                edit = {'segment_id': target['segment_id'],
                        'previous_revision': target['speaker_span_revision'],
                        'revision': target['speaker_span_revision'] + 1,
                        'base_text_revision': target['text_revision'],
                        'base_text_sha256': text_hash(target['text']),
                        'spans': proposed}
                validate_span_edit(target, edit)
                edits.append((target, edit, changed))
            if not edits:
                return
            payload = {'schema_version': 'live.speaker_span_revision.v1',
                'policy_id': self.config.foreground_review_policy,
                'edits': [edit for _, edit, _ in edits]}
            saved = self.journal.append('speaker_span_revision', payload)
            for target, edit, changed in edits:
                target['speaker_spans'] = edit['spans']
                target['speaker_span_revision'] = edit['revision']
                self.foreground_metrics['words_reassigned'] += changed
            self._emit('speaker_span_revision', edits=payload['edits'],
                       policy_id=payload['policy_id'],
                       journal_seq=saved['seq'], journal_hash=saved['entry_hash'])
        except Exception:
            self.foreground_metrics['failed'] += 1
            for original in job['parts']:
                for span in original.get('speaker_spans', []):
                    if span['speaker_status'] in ('overlap', 'unknown'):
                        self._foreground_log({'stage': 'review', 'decision': 'worker_or_publication_failed',
                            'segment_id': original['segment_id'],
                            'start_ms': span['canonical_sample_start'] // 16,
                            'end_ms': span['canonical_sample_end'] // 16})

    def _remember_timed_sources(self, segments, tokens, event_start):
        """Retain only bounded token-time metadata for a possible next-event turn."""
        if not tokens or not segments:
            return
        absolute = [{**token, 'sample_start': token['sample_start'] + event_start,
                     'sample_end': token['sample_end'] + event_start} for token in tokens]
        try:
            mapped = align_text_bytes(''.join(part['text'] if getattr(self, 'overlap_turn_enabled', False) else
                                             part['raw_asr_text'] for part in segments), absolute)
        except ValueError:
            return
        offset = 0
        for part in segments:
            length = len((part['text'] if getattr(self, 'overlap_turn_enabled', False) else
                          part['raw_asr_text']).encode('utf-8'))
            members = [token for token, mapping in zip(absolute, mapped)
                       if offset <= mapping['char_byte_start'] and
                       mapping['char_byte_end'] <= offset + length]
            try:
                align_text_bytes(part['raw_asr_text'], members)
            except ValueError:
                pass
            else:
                identifier = part['segment_id']
                self.timed_source_tokens[identifier] = members
                self.timed_source_order.append(identifier)
            offset += length
        while len(self.timed_source_order) > 32:
            self.timed_source_tokens.pop(self.timed_source_order.popleft(), None)

    def _align_with_focus(self, pcm, text, start, segments, candidate):
        """Re-align one bounded acoustic neighborhood if the first pass coalesces words.

        The first pass chooses only a text window. All displayed word times
        still come from the focused audio pass, never from character ratios.
        """
        if self.span_client is None:
            started = time.monotonic()
            self.span_client = LiveAlignerClient(self.span_worker_command, self.span_model_path)
            self.span_metrics['model_load_ms'] = round((time.monotonic()-started)*1000)
        tokens = self.span_client.align(pcm, text, start)
        mapped = align_text_bytes(text, tokens)
        boundaries = []
        offset = 0
        for segment in segments[:-1]:
            offset += len(segment['text'].encode('utf-8'))
            boundaries.append(offset)
        suspect = any(any(token['char_byte_start'] < boundary < token['char_byte_end']
                          for boundary in boundaries) or
                      token['char_byte_end'] - token['char_byte_start'] > 18
                      for token in mapped)
        if not suspect:
            return tokens, False, False
        window_start = max(start, candidate-2*16000)
        window_end = min(start+len(pcm), candidate+round(2.5*16000))
        if window_end-window_start > round(4.5*16000):
            window_end = window_start+round(4.5*16000)
        indexes = [i for i, item in enumerate(tokens)
                   if item['sample_end'] >= window_start and item['sample_start'] <= window_end]
        if not indexes:
            return tokens, False, False
        first, last = indexes[0], indexes[-1]
        encoded = text.encode('utf-8')
        focus_text = encoded[mapped[first]['char_byte_start']:mapped[last]['char_byte_end']].decode('utf-8')
        if not focus_text.strip() or len(focus_text) > 300:
            return tokens, False, False
        focus_pcm = pcm[window_start-start:window_end-start]
        try:
            focused = self.span_client.align(focus_pcm, focus_text, window_start)
            align_text_bytes(focus_text, focused)
            combined = tokens[:first] + focused + tokens[last+1:]
            align_text_bytes(text, combined)
            return combined, True, True
        except (LiveAlignerError, ValueError):
            return tokens, True, False

    def _poll_span_review(self, *, wait_seconds=0):
        job = getattr(self, 'span_job', None)
        if job is None:
            return
        future = job['future']
        if wait_seconds:
            try:
                future.result(timeout=wait_seconds)
            except Exception:
                pass
        if not future.done():
            return
        self.span_job = None
        self.span_metrics['alignment_ms'].append(round((time.monotonic()-job['queued_at'])*1000))
        try:
            tokens, focus_attempted, focus_accepted = future.result()
            self.span_metrics['focus_attempts'] += int(focus_attempted)
            self.span_metrics['focus_accepted'] += int(focus_accepted)
            current = [self.recent_segments.get(part['segment_id']) for part in job['segments']]
            if any(value is None or value['text'] != part['text'] or
                   value['text_revision'] != part['text_revision']
                   for value, part in zip(current, job['segments'])):
                self.span_metrics['skipped_stale_text'] += 1
                return
            source_boundaries = []
            offset = 0
            for part in job['segments'][:-1]:
                offset += len(part['text'].encode('utf-8'))
                source_boundaries.append(offset)
            attributed = attribute_words(job['text'], tokens, job['runs'], merge=False,
                turn_boundaries=job['turn_boundaries'],
                boundary_guard_ms=self.config.boundary_guard_ms,
                group_short_asr_tokens=job['asr_timestamps'],
                source_byte_boundaries=tuple(source_boundaries),
                same_speaker_bridge_ms=self.config.same_speaker_bridge_ms)
            if getattr(self, 'overlap_turn_enabled', False):
                attributed, _ = refine_bilateral_overlap_seams(
                    job['text'], attributed, job['runs'], tuple(source_boundaries))
            split = split_source_spans(job['segments'], attributed)
            if job['refine_only'] and any(
                    not target.get('speaker_spans') or
                    not is_monotonic_speaker_refinement(target['speaker_spans'], spans)
                    for target, spans in zip(current, split)):
                return
            edits = []
            for part, spans, target in zip(job['segments'], split, current):
                edit = {'segment_id': part['segment_id'],
                        'previous_revision': target.get('speaker_span_revision', 0),
                        'revision': target.get('speaker_span_revision', 0) + 1,
                        'base_text_revision': target['text_revision'],
                        'base_text_sha256': text_hash(target['text']), 'spans': spans}
                validate_span_edit(target, edit)
                edits.append(edit)
            if not any(len(edit['spans']) > 1 or any(span['speaker_status'] != target['speaker_status'] or
                   span['speaker_ids'] != target['speaker_ids'] for span in edit['spans'])
                   for edit, target in zip(edits, current)):
                return
            payload = {'schema_version': 'live.speaker_span_revision.v1',
                       'policy_id': self.config.word_alignment_policy, 'edits': edits}
            saved = self.journal.append('speaker_span_revision', payload)
            for edit, target in zip(edits, current):
                target['speaker_spans'] = edit['spans']
                target['speaker_span_revision'] = edit['revision']
                self.span_candidate_by_source[edit['segment_id']] = job['candidate']
                self.span_text_by_source[edit['segment_id']] = target['text']
                source_start = target['canonical_sample_start']
                source_end = target['canonical_sample_end']
                self.span_acoustic_by_source[edit['segment_id']] = [
                    {**run, 'sample_start': max(source_start, run['sample_start']),
                     'sample_end': min(source_end, run['sample_end'])}
                    for run in job['runs']
                    if run['sample_start'] < source_end and run['sample_end'] > source_start]
            self._emit('speaker_span_revision', edits=edits,
                       policy_id=payload['policy_id'],
                       journal_seq=saved['seq'], journal_hash=saved['entry_hash'])
            self.span_metrics['published'] += 1
            self._schedule_foreground_review(current, job['runs'])
        except Exception:
            self.span_metrics['alignment_failed'] += 1

    def _retry_span_after_text_revision(self, edits):
        """Invalidate old byte offsets and retry only while evidence is bounded."""
        if getattr(self, 'strategy_version', None) != 8:
            return
        affected = set()
        prior = {}
        for edit in edits:
            target = self.recent_segments.get(edit['segment_id'])
            if target is None or not target.get('speaker_spans'):
                continue
            old_text = self.span_text_by_source.get(edit['segment_id'])
            if old_text is not None:
                prior[edit['segment_id']] = (old_text, target['speaker_spans'])
            target['speaker_spans'] = None
            target['speaker_status'], target['speaker_ids'] = 'unknown', []
            self.context_speaker_locked_unknown.add(edit['segment_id'])
            candidate = self.span_candidate_by_source.get(edit['segment_id'])
            if candidate is None:
                self.span_metrics['skipped_unavailable'] += 1
                continue
            affected.add(candidate)
        for candidate in affected:
            pair = sorted((part for identifier, part in self.recent_segments.items()
                           if self.span_candidate_by_source.get(identifier) == candidate),
                          key=lambda part: part['canonical_sample_start'])
            if (not 1 <= len(pair) <= 2 or
                    any(left['canonical_sample_end'] != right['canonical_sample_start']
                        for left, right in zip(pair, pair[1:])) or
                    not pair[0]['canonical_sample_start'] <= candidate < pair[-1]['canonical_sample_end'] or
                    not any(event['sample_start'] == candidate for event in self.turn_confirmed)):
                self.span_metrics['skipped_unavailable'] += 1
                continue
            self.span_reviewed_candidates.discard(candidate)
            self._schedule_span_review(pair, pair[0]['canonical_sample_start'],
                                       pair[-1]['canonical_sample_end'])
        rebased = []
        recovered_count = 0
        for edit in edits:
            target = self.recent_segments.get(edit['segment_id'])
            if target is None or target.get('speaker_spans') or edit['segment_id'] not in prior:
                continue
            old_text, old_spans = prior[edit['segment_id']]
            spans = rebase_edge_spans(old_text, target['text'], old_spans,
                                     target['canonical_sample_start'],
                                     target['canonical_sample_end'])
            if not spans:
                spans = rebase_edge_spans_with_tokens(
                    old_text, target['text'], old_spans,
                    self.timed_source_tokens.get(edit['segment_id'], []),
                    target['canonical_sample_start'], target['canonical_sample_end'])
            if not spans:
                continue
            spans, recovered = recover_rebased_edge_acoustic(old_text, target['text'], spans,
                self.span_acoustic_by_source.get(edit['segment_id'], []))
            proposal = {'segment_id': edit['segment_id'],
                        'previous_revision': target.get('speaker_span_revision', 0),
                        'revision': target.get('speaker_span_revision', 0) + 1,
                        'base_text_revision': target['text_revision'],
                        'base_text_sha256': text_hash(target['text']), 'spans': spans}
            try:
                validate_span_edit(target, proposal)
            except ValueError:
                continue
            rebased.append(proposal)
            recovered_count += int(recovered)
        if rebased:
            payload = {'schema_version': 'live.speaker_span_revision.v1',
                       'policy_id': 'acoustic_text_edge_rebase_v2' if recovered_count else
                                    'conservative_text_edge_rebase_v1', 'edits': rebased}
            saved = self.journal.append('speaker_span_revision', payload)
            for proposal in rebased:
                target = self.recent_segments[proposal['segment_id']]
                target['speaker_spans'] = proposal['spans']
                target['speaker_span_revision'] = proposal['revision']
                self.span_text_by_source[proposal['segment_id']] = target['text']
            self._emit('speaker_span_revision', edits=rebased,
                       policy_id=payload['policy_id'],
                       journal_seq=saved['seq'], journal_hash=saved['entry_hash'])
            self.span_metrics['text_rebases'] += len(rebased)
            self.span_metrics['edge_acoustic_relabels'] += recovered_count

    def _capture_context_windows(self):
        """Decode only bounded recent audio after an opt-in B4 hard cut."""
        pending = self.context_pending
        if pending is None:
            return
        seam = pending['seam']
        for second in range(1, self.context_right_seconds + 1):
            if second in pending['windows'] or self.pcm.end < seam + second * 16000:
                continue
            start, end = seam - (8 - second) * 16000, seam + second * 16000
            if self.pcm.start > start:
                self.review_metrics['context_skipped'] += 1
                pending['windows'][second] = ''
                continue
            began = time.monotonic()
            try:
                pending['windows'][second] = self.final_asr.decode(self.pcm.read(start, end))
            except Exception:
                # An optional re-decode may fail; the original captured audio
                # and confirmed B2 text remain available.
                pending['windows'][second] = ''
                self.review_metrics['context_skipped'] += 1
                continue
            self.review_metrics['context_windows'] += 1
            self.review_metrics['context_decode_ms'] += round((time.monotonic() - began) * 1000)

    def _finish_context_review(self, segments, start):
        pending = self.context_pending
        self.context_pending = None
        if pending is None or not segments or start != pending['seam']:
            return
        left = self.recent_segments.get(pending['left_id'])
        right = segments[0]
        if (left is None or left.get('text_revision', 0) or right.get('text_revision', 0)):
            self.review_metrics['context_skipped'] += 1
            return
        if (self.strategy_version in (6, 7, 8) and
                'speaker_change_before_text_split' in right.get('flags', [])):
            # A mixed speaker span has no word-level ownership. Stage one
            # must not use its new unknown label to enable extra ASR edits.
            self.review_metrics['context_skipped'] += 1
            return
        def view(item):
            return {'id': item['segment_id'], 'session_id': self.session_id,
                    'text': item['text'], 'speaker_status': item['speaker_status'],
                    'speaker_ids': item['speaker_ids'],
                    'canonical_sample_start': item['canonical_sample_start'],
                    'canonical_sample_end': item['canonical_sample_end']}
        left_view, right_view = view(left), view(right)
        speaker_policy = 'uncertain_right_v1' if self.strategy_version in (5, 6, 7, 8) else 'strict'
        proposal = None
        for second in range(2, self.context_right_seconds + 1):
            first, next_ = pending['windows'].get(second - 1), pending['windows'].get(second)
            if not first or not next_:
                continue
            proposal = propose_revision(left_view, right_view, first, next_,
                                        speaker_policy=speaker_policy)
            if proposal is None and self.strategy_version == 8:
                proposal = propose_local_seam_revision(
                    left_view, right_view, first, next_, speaker_policy=speaker_policy)
            if proposal:
                break
        gate = speaker_gate(left_view, right_view, policy=speaker_policy)
        if (proposal is None and self.strategy_version in (5, 6, 7, 8) and
                gate in ('unassigned_right', 'right_overlap_contains_left') and
                pending['windows'].get(2) and
                self.pcm.start <= pending['seam'] - 5 * 16000 and
                self.pcm.end >= pending['seam'] + 3 * 16000):
            bucket = pending['seam'] // (60 * 16000)
            if self.context_extra_buckets.get(bucket, 0) < self.config.uncertain_right_extra_windows_per_minute:
                self.context_extra_buckets[bucket] = self.context_extra_buckets.get(bucket, 0) + 1
                began = time.monotonic()
                try:
                    third = self.final_asr.decode(self.pcm.read(
                        pending['seam'] - 5 * 16000, pending['seam'] + 3 * 16000))
                except Exception:
                    self.review_metrics['context_skipped'] += 1
                else:
                    self.review_metrics['context_windows'] += 1
                    self.review_metrics['context_uncertain_right_windows'] += 1
                    self.review_metrics['context_decode_ms'] += round((time.monotonic() - began) * 1000)
                    proposal = propose_revision(left_view, right_view,
                        pending['windows'][2], third, speaker_policy=speaker_policy)
        if proposal is None:
            return
        if (self.strategy_version == 8 and proposal.get('local_seam') and
                not right.get('speaker_spans')):
            # Publish the original right-side token evidence before the local
            # text edit changes its byte offsets. Other revisions keep the
            # established scheduling order and attribution budget.
            self._schedule_span_review(
                [right], right['canonical_sample_start'],
                right['canonical_sample_end'], force_direct=True)
        edits = []
        for item in proposal['edits']:
            target = self.recent_segments[item['segment_id']]
            if item['text'] != target['text']:
                edits.append({'segment_id': item['segment_id'],
                              'previous_revision': target['text_revision'],
                              'revision': target['text_revision'] + 1,
                              'before_sha256': item['before_sha256'],
                              'text': item['text']})
        if not edits:
            return
        policy_id = ('bounded_right_context_local_v1' if proposal.get('local_seam') else
                     'bounded_right_context_speaker_v2' if self.strategy_version in (5, 6, 7, 8) else
                     'bounded_right_context_v1')
        payload = {'schema_version': 'live.text_revision.v1', 'edits': edits,
                   'evidence_kind': 'overlap_audio_agreement', 'policy_id': policy_id}
        saved = self.journal.append('text_revision', payload)
        for edit in edits:
            target = self.recent_segments[edit['segment_id']]
            target['text'], target['text_revision'] = edit['text'], edit['revision']
        self._emit('text_revision', edits=edits,
                   evidence_kind='overlap_audio_agreement', policy_id=policy_id,
                   journal_seq=saved['seq'], journal_hash=saved['entry_hash'])
        self._retry_span_after_text_revision(edits)
        self.review_metrics['context_revisions'] += 1
        if proposal['speaker_gate'] != 'same_acoustic_label':
            self.review_metrics['context_uncertain_right_revisions'] += 1
        if proposal['speaker_gate'] == 'unassigned_right' and right['speaker_status'] == 'unknown':
            self.context_speaker_locked_unknown.add(right['segment_id'])
            self.review_metrics['context_unknown_speaker_locks'] += 1
        self.review_metrics['text_revisions'] += len(edits)

    def _review_overlap_text(self, segments, asr_tokens, start, end):
        """Schedule bounded secondary ASR without pausing microphone processing."""
        if (not self.overlap_turn_enabled or self.overlap_asr is None or
                len(segments) != 1 or not asr_tokens or
                segments[0]['speaker_status'] != 'overlap' or
                segments[0]['text'] != segments[0]['raw_asr_text']):
            return asr_tokens
        if self.overlap_job is not None:
            self.overlap_text_metrics['skipped_busy'] += 1
            return asr_tokens
        # The word-owner tracker may not have sealed a recent overlap when the
        # source ASR finishes. The frame evidence that marked the source mixed
        # is already available, so use it only to choose a review crop.
        step = round(self.nemo.frame_seconds * 16000)
        eligible = []
        for frame_index, probabilities in self.frames:
            sample = frame_index * step
            if not start <= sample < end-1500*16:
                continue
            if sum(value >= self.config.speaker_on for value in probabilities) < 2:
                continue
            if eligible and eligible[-1]['sample_end'] == sample:
                eligible[-1]['sample_end'] = sample+step
            else:
                eligible.append({'sample_start': sample, 'sample_end': sample+step})
        eligible = [run for run in eligible
                    if run['sample_end']-run['sample_start'] >= 160*16 and
                    run['sample_end'] <= end-1500*16]
        if not eligible:
            return asr_tokens
        turn = eligible[-1]
        focus_start = max(start, turn['sample_start']-600*16)
        focus_end = min(end, turn['sample_end']+1600*16)
        if not (focus_end-focus_start >= 16000 and
                start >= self.pcm.start and end <= self.pcm.end):
            return asr_tokens
        bucket = start // (60*16000)
        if self.overlap_text_buckets.get(bucket, 0) >= self.config.overlap_text_reviews_per_minute:
            self.overlap_text_metrics['skipped_budget'] += 1
            return asr_tokens
        self.overlap_text_buckets[bucket] = self.overlap_text_buckets.get(bucket, 0) + 1
        full_pcm = self.pcm.read(start, end).copy()
        focus_pcm = self.pcm.read(focus_start, focus_end).copy()
        future = self.overlap_executor.submit(self._run_overlap_redecode,
                                              full_pcm, focus_pcm)
        self.overlap_job = {
            'future': future, 'segment_id': segments[0]['segment_id'],
            'source_text': segments[0]['text'],
            'text_revision': segments[0]['text_revision'],
            'tokens': [{**token, 'sample_start': token['sample_start']+start,
                        'sample_end': token['sample_end']+start} for token in asr_tokens],
            'focus_start_ms': focus_start//16, 'focus_end_ms': focus_end//16}
        return asr_tokens

    def _run_overlap_redecode(self, full_pcm, focus_pcm):
        return (self.overlap_asr.decode_result(full_pcm),
                self.overlap_asr.decode_result(focus_pcm))

    def _poll_overlap_text(self, *, wait_seconds=0):
        job = self.overlap_job
        if job is None:
            return
        future = job['future']
        if wait_seconds:
            try:
                future.result(timeout=wait_seconds)
            except Exception:
                pass
        if not future.done():
            return
        # Keep the result until acoustic and foreground span jobs finish. A
        # same-length correction can then rebase their exact byte ranges.
        target = self.recent_segments.get(job['segment_id'])
        if (target is not None and target.get('speaker_spans') is None and
                self.span_job is not None):
            return
        if (self.foreground_job is not None and
                any(part['segment_id'] == job['segment_id']
                    for part in self.foreground_job['parts'])):
            return
        self.overlap_job = None
        try:
            full, focus = future.result()
            self.overlap_text_metrics['reviewed'] += 1
            self.overlap_text_metrics['decode_ms'] += full['decode_ms'] + focus['decode_ms']
            if (target is None or target['text'] != job['source_text'] or
                    target['text_revision'] != job['text_revision'] or
                    target.get('speaker_spans') is None):
                self.overlap_text_metrics['skipped_stale'] += 1
                return
            ordered = sorted(list(self.turn_recent_runs) + self.turn_tracker.snapshot(),
                             key=lambda run: run['sample_start'])
            revised, revised_tokens, audit = propose_clean_word_substitutions(
                target['text'], job['tokens'], ordered, full['text'], focus['text'])
            self.overlap_text_metrics['reviews'].append({
                'segment_id': job['segment_id'],
                'focus_start_ms': job['focus_start_ms'],
                'focus_end_ms': job['focus_end_ms'],
                'full_decode': full['text'], 'focus_decode': focus['text'],
                'proposed_edits': audit})
            if not audit:
                return
            if len(revised.encode('utf-8')) != len(target['text'].encode('utf-8')):
                raise ValueError('OVERLAP_TEXT_LENGTH_CHANGED')
            edit = {'segment_id': target['segment_id'],
                    'previous_revision': target['text_revision'],
                    'revision': target['text_revision']+1,
                    'before_sha256': text_hash(target['text']), 'text': revised}
            payload = {'schema_version': 'live.text_revision.v1', 'edits': [edit],
                       'evidence_kind': 'independent_audio_redecode_agreement',
                       'policy_id': self.config.overlap_text_review_policy,
                       'candidate_model_lock_sha256': self.overlap_asr_asset_lock_sha256}
            # The old text and new text have identical UTF-8 byte positions.
            # Restore the already verified acoustic spans as a new revision;
            # otherwise journal replay would correctly invalidate them.
            span_edit = {'segment_id': target['segment_id'],
                         'previous_revision': target['speaker_span_revision'],
                         'revision': target['speaker_span_revision']+1,
                         'base_text_revision': edit['revision'],
                         'base_text_sha256': text_hash(revised),
                         'spans': [span.copy() for span in target['speaker_spans']]}
            validate_span_edit({**target, 'text': revised,
                                'text_revision': edit['revision']}, span_edit)
            saved = self.journal.append('text_revision', payload)
            target['text'], target['text_revision'] = revised, edit['revision']
            self._emit('text_revision', edits=[edit],
                       evidence_kind=payload['evidence_kind'], policy_id=payload['policy_id'],
                       journal_seq=saved['seq'], journal_hash=saved['entry_hash'])
            span_payload = {'schema_version': 'live.speaker_span_revision.v1',
                            'policy_id': self.config.overlap_text_review_policy + '_same_byte_rebase',
                            'edits': [span_edit]}
            saved_span = self.journal.append('speaker_span_revision', span_payload)
            target['speaker_span_revision'] = span_edit['revision']
            self._emit('speaker_span_revision', edits=[span_edit],
                       policy_id=span_payload['policy_id'],
                       journal_seq=saved_span['seq'], journal_hash=saved_span['entry_hash'])
            self.timed_source_tokens[target['segment_id']] = revised_tokens
            self.span_text_by_source[target['segment_id']] = revised
            self.overlap_text_metrics['revised'] += len(audit)
        except (LocalASRError, ValueError, RuntimeError, OSError):
            self.overlap_text_metrics['failed'] += 1

    def _review_successor_tail(self, segments):
        """Revisit one prior source after the following voice is confirmed."""
        if (not self.successor_tail_enabled or len(self.previous_span_segments) != 1 or
                len(segments) != 1):
            return
        prior, successor = self.previous_span_segments[0], segments[0]
        target = self.recent_segments.get(prior['segment_id'])
        if (target is None or target.get('speaker_spans') or
                target.get('text') != target.get('raw_asr_text') or
                prior['canonical_sample_end'] != successor['canonical_sample_start'] or
                prior['speaker_status'] != 'assigned' or
                successor['speaker_status'] != 'assigned' or
                len(prior['speaker_ids']) != 1 or len(successor['speaker_ids']) != 1 or
                prior['speaker_ids'] == successor['speaker_ids']):
            return
        tokens = self.timed_source_tokens.get(prior['segment_id'])
        if not tokens:
            return
        self.successor_tail_metrics['eligible_pairs'] += 1
        proposed = propose_successor_tail_spans(
            target['text'], tokens, list(self.frames), self.nemo.frame_seconds,
            prior['canonical_sample_start'], prior['canonical_sample_end'],
            successor['canonical_sample_end'], prior['speaker_ids'][0],
            successor['speaker_ids'][0], tuple(self.evidence_gaps))
        if proposed is None:
            self.successor_tail_metrics['abstained'] += 1
            return
        edit = {'segment_id': target['segment_id'],
                'previous_revision': target.get('speaker_span_revision', 0),
                'revision': target.get('speaker_span_revision', 0) + 1,
                'base_text_revision': target['text_revision'],
                'base_text_sha256': text_hash(target['text']), 'spans': proposed}
        validate_span_edit(target, edit)
        payload = {'schema_version': 'live.speaker_span_revision.v1',
                   'policy_id': self.config.successor_tail_review_policy,
                   'edits': [edit]}
        saved = self.journal.append('speaker_span_revision', payload)
        target['speaker_spans'] = proposed
        target['speaker_span_revision'] = edit['revision']
        self.successor_tail_metrics['revised'] += 1
        self._emit('speaker_span_revision', edits=[edit], policy_id=payload['policy_id'],
                   journal_seq=saved['seq'], journal_hash=saved['entry_hash'])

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
        asr_tokens = None
        if self.strategy_version == 8:
            text, asr_tokens = self.final_asr.decode_timed(self.pcm.read(start, end))
        else:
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
            if self.strategy_version in (6, 7, 8) and len(group['segments']) > 1:
                # The existing split has independent ASR for both sides, but
                # its timestamp may lag an acoustically emerging successor.
                # With no word times, demote only the potentially mixed left
                # text span; never move its words or invent a precise owner.
                for left_part, right_part in zip(group['segments'], group['segments'][1:]):
                    if (left_part['speaker_status'] != 'assigned' or
                            right_part['speaker_status'] != 'assigned' or
                            len(left_part['speaker_ids']) != 1 or
                            len(right_part['speaker_ids']) != 1):
                        continue
                    early = confirmed_early_speaker_turn(
                        self.frames, self.nemo.frame_seconds,
                        left_part['sample_start'], left_part['sample_end'],
                        right_part['sample_end'], left_part['speaker_ids'][0],
                        right_part['speaker_ids'][0], self.config)
                    if early is not None:
                        left_part['speaker_status'] = 'unknown'
                        left_part['speaker_ids'] = []
                        left_part['flags'] = ['speaker_change_before_text_split']
                        self.review_metrics['speaker_tail_guarded'] += 1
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
            if self.overlap_turn_enabled:
                asr_tokens = self._review_overlap_text(segments, asr_tokens, start, end)
            if self.strategy_version == 8:
                self._remember_timed_sources(segments, asr_tokens, start)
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
        if self.strategy_version in (4, 5, 6, 7, 8):
            self._finish_context_review(segments, start)
            if (segments and end - start == 8 * 16000 and
                    segments[-1]['canonical_sample_end'] == end):
                bucket = end // (60 * 16000)
                if self.context_buckets.get(bucket, 0) < 6:
                    self.context_buckets[bucket] = self.context_buckets.get(bucket, 0) + 1
                    self.context_pending = {'seam': end,
                                            'left_id': segments[-1]['segment_id'], 'windows': {}}
        self._schedule_span_review(segments, start, end, asr_tokens)
        if self.successor_tail_enabled:
            self._review_successor_tail(segments)
        if self.strategy_version == 8:
            for part in segments:
                spans = part.get('speaker_spans') or []
                unknown = [span for span in spans if span['speaker_status'] == 'unknown']
                revised = part.get('text') != part.get('raw_asr_text')
                tail_unknown = (spans and spans[-1]['speaker_status'] == 'unknown' and
                                spans[-1]['canonical_sample_end'] >=
                                part['canonical_sample_end'] - 800 * 16)
                if unknown and (revised or tail_unknown):
                    self.pending_tail_refresh.append({
                        'ids': [part['segment_id']],
                        'start': part['canonical_sample_start'],
                        'end': part['canonical_sample_end'],
                        'ready_sample': (min(span['canonical_sample_end'] for span in unknown)
                                         + 120 * 16 if revised else part['canonical_sample_end'])})
                    if revised:
                        self.span_metrics['revised_refresh_enqueued'] += 1
                        self._refresh_revised_source_spans(part)
            while len(self.pending_tail_refresh) > 2:
                self.pending_tail_refresh.popleft()
        self.previous_span_segments = segments
        retain = (7 * 16000 if self.context_pending else
                  40000 if self.review_enabled else 8000)
        if getattr(self, 'foreground_enabled', False):
            # 8.5 s pre-roll + an 8 s active epoch stays below the existing
            # 17 s hard cap while still covering any final 10 s review crop.
            retain = max(retain, 136000)
        self.pcm.release_before(max(self.pcm.start, min(self.pcm.end, end - retain)))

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
            self._retry_span_after_text_revision(batch)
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
        self._retry_span_after_text_revision(edits)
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
                if self.strategy_version == 8:
                    self.span_candidate_by_source.pop(segment_id, None)
                    self.span_text_by_source.pop(segment_id, None)
                    self.span_acoustic_by_source.pop(segment_id, None)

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

    def _make_pcm_room(self, next_end):
        """Fallback if a frame arrives before proactive retention makes room.

        Never evict unconfirmed audio. Regular cleanup runs after every frame;
        this path also handles unusually long pending context or frame sizes.
        """
        required_start = next_end - self.pcm.capacity
        if required_start <= self.pcm.start:
            return
        protected_start = min(self.committed_end,
                              self.active_start if self.active_start is not None
                              else self.committed_end)
        if required_start > protected_start:
            raise LiveOverloaded("LIVE_OVERLOADED: unconfirmed PCM exceeds hard limit")
        old_start = self.pcm.start
        self.pcm.release_before(required_start)
        self.pcm_guard_events += 1
        self.pcm_guard_released_samples += required_start - old_start
        while self.frames and round(self.frames[0][0] * self.nemo.frame_seconds * 16000) < self.pcm.start:
            self.frames.popleft()

    def _release_confirmed_pcm(self):
        """Slide the confirmed context after each frame, without losing review crops."""
        # A VAD final can end before the latest input frame. Keep two extra
        # seconds so an optional 10-second foreground crop is still available
        # when the span review schedules it just after that final.
        target = self.pcm.end - 12 * 16000
        protected_start = min(self.committed_end,
                              self.active_start if self.active_start is not None
                              else self.committed_end)
        target = min(target, protected_start)
        pending = self.context_pending
        if pending is not None and self.pcm.end - pending['seam'] <= 8 * 16000:
            target = min(target, pending['seam'] - 7 * 16000)
        target = max(self.pcm.start, target)
        if target <= self.pcm.start:
            return
        released = target - self.pcm.start
        self.pcm.release_before(target)
        self.pcm_proactive_events += 1
        self.pcm_proactive_released_samples += released
        while self.frames and round(self.frames[0][0] * self.nemo.frame_seconds * 16000) < self.pcm.start:
            self.frames.popleft()

    def audio(self, payload):
        self._poll_span_review()
        if getattr(self, 'overlap_turn_enabled', False):
            self._poll_overlap_text()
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
        self._make_pcm_room(end)
        self.pcm.append(start, canonical)
        self.pcm_peak_retained_samples = max(self.pcm_peak_retained_samples,
                                             self.pcm.retained_samples)
        if getattr(self, 'strategy_version', 1) in (4, 5, 6, 7, 8):
            self._capture_context_windows()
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
            if (getattr(self, 'strategy_version', 1) in (4, 5, 6, 7, 8) and self.context_pending and
                    end - self.context_pending['seam'] <= 8 * 16000):
                reserve = self.context_pending['seam'] - 7 * 16000
            elif (getattr(self, 'review_enabled', False) and self.last_segment and
                    self.last_segment['canonical_sample_end'] -
                    self.last_segment['canonical_sample_start'] ==
                    self.config.max_segment_ms * 16 and
                    end - self.last_segment['canonical_sample_end'] <= 8 * 16000):
                reserve = self.last_segment['canonical_sample_end'] - 40000
            foreground_keep = (self.pcm.end - 136000
                               if getattr(self, 'foreground_enabled', False) else
                               self.pcm.end - 2 * 16000)
            self.pcm.release_before(max(self.pcm.start,
                min(self.pcm.end, reserve if reserve is not None else foreground_keep,
                    foreground_keep)))
            while self.frames and round(self.frames[0][0] * self.nemo.frame_seconds * 16000) < self.pcm.start:
                self.frames.popleft()
        self._release_confirmed_pcm()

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
        self._poll_span_review(wait_seconds=8)
        if getattr(self, 'foreground_enabled', False):
            self._poll_foreground_review(wait_seconds=8)
        if getattr(self, 'overlap_turn_enabled', False):
            self._poll_overlap_text(wait_seconds=8)
        if getattr(self, 'turn_tracker', None):
            for run in self.turn_tracker.finish():
                self._write_shadow_run(run)
            if self.turn_shadow_pending:
                self.turn_shadow.write(json.dumps({'kind': 'run', **self.turn_shadow_pending}, ensure_ascii=False) + '\n')
                self.turn_shadow_pending = None
            self.turn_shadow.write(json.dumps({'kind': 'summary', **self.turn_tracker.counters,
                'pcm_guard_events': self.pcm_guard_events,
                'pcm_guard_released_samples': self.pcm_guard_released_samples,
                'pcm_proactive_events': self.pcm_proactive_events,
                'pcm_proactive_released_samples': self.pcm_proactive_released_samples,
                'pcm_peak_retained_samples': self.pcm_peak_retained_samples}) + '\n')
            self.turn_shadow.flush()
        if getattr(self, 'contract_version', 1) in (2, 3):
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
        if getattr(self, 'contract_version', 1) in (2, 3):
            payload['nearline_metrics'] = self.review_metrics
        if getattr(self, 'strategy_version', None) == 8:
            payload['span_metrics'] = self.span_metrics
        if getattr(self, 'foreground_enabled', False):
            payload['foreground_metrics'] = self.foreground_metrics
        if getattr(self, 'overlap_turn_enabled', False):
            payload['overlap_text_metrics'] = self.overlap_text_metrics
        if getattr(self, 'successor_tail_enabled', False):
            payload['successor_tail_metrics'] = self.successor_tail_metrics
        item = self.journal.append("stopped", payload)
        self._emit("stopped", reason_code=value["reason_code"],
                   captured_ms=self.clock.next_canonical // 16,
                   journal_seq=item["seq"], journal_hash=item["entry_hash"])
        return 0

    def close(self, *, retain_models=False):
        self.foreground_cancel.set()
        if self.review_executor:
            self.review_cancel.set()
            self.review_executor.shutdown(wait=retain_models, cancel_futures=True)
        if self.span_executor:
            self.span_executor.shutdown(wait=retain_models, cancel_futures=True)
        if self.span_client:
            self.span_client.close()
        if self.foreground_client and not retain_models:
            self.foreground_client.close()
        if self.foreground_diagnostics:
            for item in self.foreground_deferred:
                self._foreground_log({'stage': 'retry', 'decision': 'insufficient_right_context_at_stop',
                    'segment_id': item['segment_id'], 'start_ms': item['start_ms'],
                    'end_ms': item['end_ms']})
            self.foreground_diagnostics.close()
        if self.foreground_executor:
            self.foreground_executor.shutdown(wait=True, cancel_futures=True)
        if self.overlap_executor:
            self.overlap_executor.shutdown(wait=True, cancel_futures=True)
        if self.journal:
            self.journal.close()
        if self.turn_shadow:
            self.turn_shadow.close()
        if not retain_models:
            self.nemo.close()
            self.preview.close()
            self.final_asr.close()
            if self.overlap_asr is not None:
                self.overlap_asr.close()


def _load_session_request(request_path: str, runtime: dict):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    if request.get("schema_version") not in ("live.session.request.v1", "live.session.request.v2",
                                              "live.session.request.v3", "live.session.request.v4",
                                              "live.session.request.v5", "live.session.request.v6",
                                              "live.session.request.v7", "live.session.request.v8"):
        raise LiveSessionError("LIVE_PROTOCOL_INVALID")
    if (runtime.get("schema_version") == "runtime_manifest.v2" and
            request.get("managed_data_root") != runtime.get("managed_data_root")):
        raise LiveSessionError("LIVE_PATH_INVALID")
    return request


def execute(request_path: str, runtime: dict):
    request = _load_session_request(request_path, runtime)
    session = LiveSession(request, runtime)
    try:
        session.ready()
        while frame := read_frame(sys.stdin.buffer):
            kind, payload = frame
            if kind == 1:
                session.start(json_control(payload))
            elif kind == 2:
                session.audio(payload)
            elif kind == 3:
                return session.stop(json_control(payload))
            else:
                raise LiveSessionError("LIVE_PROTOCOL_INVALID")
        raise LiveSessionError("LIVE_WORKER_EXITED")
    finally:
        session.close()


def execute_reusable(request_path: str, runtime: dict):
    """Keep model weights resident while each capture gets fresh acoustic state."""
    if runtime.get('schema_version') != 'runtime_manifest.v2':
        raise LiveSessionError('RUNTIME_MANIFEST_INVALID')
    shared = None
    session = None
    next_path = request_path
    try:
        while True:
            request = _load_session_request(next_path, runtime)
            session = LiveSession(request, runtime, shared=shared)
            session.ready()
            while True:
                frame = read_frame(sys.stdin.buffer)
                if frame is None:
                    if session.started:
                        raise LiveSessionError('LIVE_WORKER_EXITED')
                    return 0
                kind, payload = frame
                if kind == 1:
                    session.start(json_control(payload))
                elif kind == 2:
                    session.audio(payload)
                elif kind == 3:
                    session.stop(json_control(payload))
                    break
                elif kind == 4 and not session.started:
                    break
                else:
                    raise LiveSessionError('LIVE_PROTOCOL_INVALID')
            if shared is None:
                shared = LiveReusableResources(session, session.model_identity)
            session.close(retain_models=True)
            session._emit('idle')
            session = None
            # A startup warmup may release its preflight reservation after
            # loading, without creating a recording task. The next request
            # then arrives later through the existing reconfigure frame.
            parked = kind == 4 and json_control(payload) == {'park': True}
            command = read_frame(sys.stdin.buffer) if kind == 3 or parked else (kind, payload)
            if command is None:
                return 0
            if command[0] != 4:
                raise LiveSessionError('LIVE_PROTOCOL_INVALID')
            control = json_control(command[1])
            path = control.get('request_path')
            root = Path(runtime['managed_data_root']).resolve() / 'runtime'
            if (not isinstance(path, str) or not path or
                    Path(path).resolve().parent != root):
                raise LiveSessionError('LIVE_PATH_INVALID')
            next_path = path
    finally:
        if session is not None:
            session.close(retain_models=shared is not None)
        if shared is not None:
            shared.close()
