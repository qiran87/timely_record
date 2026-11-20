"""Bounded same-event and adjacent-event word review scheduling."""
from collections import deque
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_session import LiveSession


class CapturingExecutor:
    def __init__(self):
        self.args = None

    def submit(self, _function, *args):
        self.args = args
        return Future()


def source(identifier, start, end, text):
    return {'segment_id': identifier, 'canonical_sample_start': start,
            'canonical_sample_end': end, 'text': text, 'text_revision': 0}


def session_for(left, right, candidate):
    session = LiveSession.__new__(LiveSession)
    session.strategy_version = 8
    session.config = SimpleNamespace(max_retro_ms=2500,
        max_alignment_candidates_per_minute=2,
        max_direct_alignment_events_per_minute=12,
        allow_cold_aligner_fallback=True)
    session.turn_confirmed = deque([{'kind': 'confirmed',
        'sample_start': candidate, 'sample_end': candidate+160}])
    session.previous_span_segments = [left]
    session.timed_source_tokens = {}
    session.timed_source_order = deque()
    session.span_reviewed_candidates = set()
    session.span_candidate_by_source = {}
    session.span_text_by_source = {}
    session.span_acoustic_by_source = {}
    session.context_speaker_locked_unknown = set()
    session.span_job = None
    session.span_buckets = {}
    session.direct_span_buckets = {}
    session.span_metrics = {'queued': 0, 'skipped_busy': 0,
        'skipped_budget': 0, 'skipped_unavailable': 0,
        'direct_budget_skips': 0, 'fallback_budget_skips': 0,
        'mixed_source_reviews': 0, 'text_rebases': 0,
        'edge_acoustic_relabels': 0,
        'cold_fallback_skipped': 0,
        'asr_timestamps_used': 0, 'fallback_alignment_used': 0}
    session.recent_segments = {item['segment_id']: item for item in (left, right)}
    session.turn_recent_runs = deque()
    session.turn_tracker = SimpleNamespace(snapshot=lambda: [], frame_samples=160)
    session.span_executor = CapturingExecutor()
    session.span_client = None
    session.span_worker_command = ['python', 'worker.py']
    session.span_model_path = Path(__file__).parent
    session._align_with_focus = lambda *_args: None
    session.pcm = SimpleNamespace(start=0,
        read=lambda start, end: np.zeros(end-start, dtype='float32'))
    return session


class SpanSchedulingTests(unittest.TestCase):
    def test_adjacent_sources_are_one_atomic_candidate_when_audio_fits(self):
        left = source('left', 0, 3*16000, '甲')
        right = source('right', 3*16000, 4*16000, '乙')
        session = session_for(left, right, 3*16000-160)
        session._schedule_span_review([right], 3*16000, 4*16000)
        self.assertEqual(session.span_metrics['queued'], 1)
        self.assertEqual([part['segment_id'] for part in session.span_job['segments']],
                         ['left', 'right'])
        self.assertEqual(session.span_executor.args[1:3], ('甲乙', 0))
        self.assertIn(3*16000-160, session.span_reviewed_candidates)

    def test_adjacent_sources_over_eight_seconds_abstain(self):
        left = source('left', 0, 8*16000, '甲')
        right = source('right', 8*16000, 9*16000, '乙')
        session = session_for(left, right, 8*16000-160)
        session._schedule_span_review([right], 8*16000, 9*16000)
        self.assertEqual(session.span_metrics['queued'], 0)
        self.assertEqual(session.span_metrics['skipped_unavailable'], 1)
        self.assertIsNone(session.span_job)

    def test_cold_aligner_is_not_loaded_during_default_capture(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '乙')
        session = session_for(left, right, 16000)
        session.config.allow_cold_aligner_fallback = False
        session.previous_span_segments = []
        session.span_client = None
        session._schedule_span_review([left, right], 0, 32000)
        self.assertEqual(session.span_metrics['cold_fallback_skipped'], 1)
        self.assertEqual(session.span_metrics['queued'], 0)

    def test_same_event_reuses_formal_asr_token_times(self):
        left = source('old', 0, 16000, '甲')
        right = source('new', 16000, 32000, '乙')
        session = session_for(left, right, 16000)
        session.previous_span_segments = []
        session.turn_confirmed[0]['sample_start'] = 16000
        observed = []
        session._poll_span_review = lambda: observed.append(session.span_job)
        session._schedule_span_review([left, right], 0, 32000, [
            {'text': '甲', 'sample_start': 1000, 'sample_end': 8000},
            {'text': '乙', 'sample_start': 17000, 'sample_end': 25000}])
        self.assertEqual(session.span_metrics['asr_timestamps_used'], 1)
        self.assertEqual(session.span_metrics['fallback_alignment_used'], 0)
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0]['future'].result()[0][1]['sample_start'], 17000)

    def test_two_event_token_times_need_no_old_pcm_copy(self):
        left = source('left', 0, 8*16000, '甲')
        right = source('right', 8*16000, 16*16000, '乙')
        session = session_for(left, right, 8*16000-160)
        session.timed_source_tokens = {
            'left': [{'text': '甲', 'sample_start': 7*16000,
                      'sample_end': 8*16000}],
            'right': [{'text': '乙', 'sample_start': 8*16000,
                       'sample_end': 9*16000}]}
        session.pcm.start = 15*16000
        session.pcm.read = lambda *_: self.fail('Direct token times must not reread PCM')
        observed = []
        session._poll_span_review = lambda: observed.append(session.span_job)
        session._schedule_span_review([right], 8*16000, 16*16000)
        self.assertEqual(session.span_metrics['asr_timestamps_used'], 1)
        self.assertEqual([part['segment_id'] for part in observed[0]['segments']],
                         ['left', 'right'])

    def test_direct_timestamps_do_not_consume_costly_fallback_budget(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '乙')
        session = session_for(left, right, 16000)
        session.previous_span_segments = []
        session.span_buckets = {0: 2}
        observed = []
        session._poll_span_review = lambda: observed.append(session.span_job)
        session._schedule_span_review([left, right], 0, 32000, [
            {'text': '甲', 'sample_start': 1000, 'sample_end': 8000},
            {'text': '乙', 'sample_start': 17000, 'sample_end': 25000}])
        self.assertEqual(session.span_metrics['queued'], 1)
        self.assertEqual(session.span_metrics['direct_budget_skips'], 0)
        self.assertEqual(session.span_buckets[0], 2)

    def test_mixed_source_without_confirmed_turn_uses_existing_token_times(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '乙')
        right['speaker_status'] = 'overlap'
        session = session_for(left, right, 16000)
        session.turn_confirmed.clear()
        session.previous_span_segments = []
        observed = []
        session._poll_span_review = lambda: observed.append(session.span_job)
        session._schedule_span_review([right], 16000, 32000, [
            {'text': '乙', 'sample_start': 3000, 'sample_end': 11000}])
        self.assertEqual(session.span_metrics['mixed_source_reviews'], 1)
        self.assertEqual(observed[0]['turn_boundaries'], ())

    def test_source_token_cache_only_keeps_exact_full_source_matches(self):
        left = source('left', 0, 16000, '甲，')
        right = source('right', 16000, 32000, '乙')
        left['raw_asr_text'], right['raw_asr_text'] = left['text'], right['text']
        session = session_for(left, right, 16000)
        session._remember_timed_sources([left, right], [
            {'text': '甲', 'sample_start': 1000, 'sample_end': 8000},
            {'text': '乙', 'sample_start': 17000, 'sample_end': 25000}], 0)
        self.assertEqual(list(session.timed_source_tokens), ['left', 'right'])

    def test_text_revision_invalidates_span_and_requeues_bounded_candidate(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '乙')
        session = session_for(left, right, 20000)
        right.update(speaker_spans=[{'char_byte_start': 0, 'char_byte_end': 3}],
                     speaker_status='assigned', speaker_ids=['speaker_1'])
        session.span_candidate_by_source = {'right': 20000}
        session.span_reviewed_candidates.add(20000)
        observed = []
        session._schedule_span_review = lambda *args: observed.append(args)
        session._retry_span_after_text_revision([{'segment_id': 'right'}])
        self.assertIsNone(right['speaker_spans'])
        self.assertEqual(right['speaker_status'], 'unknown')
        self.assertEqual(right['speaker_ids'], [])
        self.assertIn('right', session.context_speaker_locked_unknown)
        self.assertNotIn(20000, session.span_reviewed_candidates)
        self.assertEqual(observed[0][1:], (16000, 32000))

    def test_retry_with_cached_token_times_does_not_require_pcm(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '乙')
        session = session_for(left, right, 20000)
        session.previous_span_segments = []
        session.timed_source_tokens = {'right': [
            {'text': '乙', 'sample_start': 19000, 'sample_end': 25000}]}
        session.pcm.start = 32000
        session.pcm.read = lambda *_: self.fail('Cached token retry must not read PCM')
        observed = []
        session._poll_span_review = lambda: observed.append(session.span_job)
        session._schedule_span_review([right], 16000, 32000)
        self.assertEqual(session.span_metrics['asr_timestamps_used'], 1)
        self.assertEqual(observed[0]['future'].result()[0][0]['sample_start'], 19000)

    def test_cross_source_text_revision_requeues_both_sides_atomically(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '乙')
        session = session_for(left, right, 15000)
        for part in (left, right):
            part.update(speaker_spans=[{'char_byte_start': 0, 'char_byte_end': 3}],
                        speaker_status='assigned', speaker_ids=['speaker_1'])
        session.span_candidate_by_source = {'left': 15000, 'right': 15000}
        session.span_reviewed_candidates.add(15000)
        observed = []
        session._schedule_span_review = lambda *args: observed.append(args)
        session._retry_span_after_text_revision([{'segment_id': 'right'}])
        self.assertIsNone(right['speaker_spans'])
        self.assertEqual([part['segment_id'] for part in observed[0][0]], ['left', 'right'])
        self.assertEqual(observed[0][1:], (0, 32000))

    def test_late_prefix_text_revision_retains_only_old_acoustic_bytes(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '丙乙')
        session = session_for(left, right, 20000)
        right.update(text_revision=1, speaker_span_revision=1,
                     speaker_status='assigned', speaker_ids=['speaker_1'],
                     speaker_spans=[{'char_byte_start': 0, 'char_byte_end': 3,
                         'canonical_sample_start': 19000,
                         'canonical_sample_end': 25000,
                         'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                         'time_evidence': 'aligned_acoustic'}])
        session.span_text_by_source = {'right': '乙'}
        emitted = []
        session.journal = SimpleNamespace(append=lambda kind, payload:
            emitted.append((kind, payload)) or {'seq': 1, 'entry_hash': '0'*64})
        session._emit = lambda *_args, **_kwargs: None
        session._retry_span_after_text_revision([{'segment_id': 'right'}])
        self.assertEqual(session.span_metrics['text_rebases'], 1)
        self.assertEqual([span['speaker_status'] for span in right['speaker_spans']],
                         ['unknown', 'assigned'])
        self.assertEqual(right['speaker_span_revision'], 2)
        self.assertEqual(emitted[0][1]['policy_id'], 'conservative_text_edge_rebase_v1')

    def test_late_prefix_text_revision_uses_retained_acoustic_gap(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '丙乙')
        session = session_for(left, right, 20000)
        right.update(text_revision=1, speaker_span_revision=1,
                     speaker_status='assigned', speaker_ids=['speaker_1'],
                     speaker_spans=[{'char_byte_start': 0, 'char_byte_end': 3,
                         'canonical_sample_start': 19000,
                         'canonical_sample_end': 25000,
                         'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                         'time_evidence': 'aligned_acoustic'}])
        session.span_text_by_source = {'right': '乙'}
        session.span_acoustic_by_source = {'right': [{
            'sample_start': 16000, 'sample_end': 32000,
            'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
            'evidence_complete': True}]}
        emitted = []
        session.journal = SimpleNamespace(append=lambda kind, payload:
            emitted.append((kind, payload)) or {'seq': 1, 'entry_hash': '0'*64})
        session._emit = lambda *_args, **_kwargs: None
        session._retry_span_after_text_revision([{'segment_id': 'right'}])
        self.assertEqual(session.span_metrics['edge_acoustic_relabels'], 1)
        self.assertEqual([span['speaker_status'] for span in right['speaker_spans']],
                         ['assigned', 'assigned'])
        self.assertEqual(emitted[0][1]['policy_id'], 'acoustic_text_edge_rebase_v2')

    def test_later_acoustic_frames_trigger_one_bounded_tail_refresh(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '乙')
        right['speaker_spans'] = [{'char_byte_start': 0, 'char_byte_end': 3,
                                   'speaker_status': 'unknown'}]
        session = session_for(left, right, 16000)
        session.pending_tail_refresh = deque([{'ids': ['right'], 'start': 16000,
                                               'end': 32000}])
        session.clock = SimpleNamespace(next_canonical=34000)
        calls = []
        session._schedule_span_review = lambda *args, **kwargs: calls.append((args, kwargs))
        session._refresh_recent_tails([(199, ())])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], {'force_direct': True, 'refine_only': True})
        self.assertFalse(session.pending_tail_refresh)

    def test_revised_tail_keeps_bounded_future_acoustic_retry(self):
        left = source('left', 0, 16000, '甲')
        right = source('right', 16000, 32000, '乙')
        right.update(raw_asr_text='乙', text='丙乙',
                     speaker_spans=[{'speaker_status': 'unknown'}])
        session = session_for(left, right, 16000)
        session.pending_tail_refresh = deque([{'ids': ['right'], 'start': 16000,
                                               'end': 32000, 'ready_sample': 20000}])
        session.clock = SimpleNamespace(next_canonical=34000)
        calls = []
        session._refresh_revised_source_spans = lambda part: calls.append(part['text']) or True
        session._refresh_recent_tails([(139, ())])
        self.assertEqual(calls, ['丙乙'])
        self.assertEqual(len(session.pending_tail_refresh), 1)
        session._refresh_recent_tails([(140, ())])
        self.assertEqual(calls, ['丙乙'])
        session._refresh_recent_tails([(180, ())])
        self.assertEqual(calls, ['丙乙', '丙乙'])
        session.clock.next_canonical = 64001
        session._refresh_recent_tails([(200, ())])
        self.assertFalse(session.pending_tail_refresh)


if __name__ == '__main__':
    unittest.main()
