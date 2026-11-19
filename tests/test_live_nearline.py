import sys
import unittest
import io
import json
import tempfile
from contextlib import redirect_stdout
from concurrent.futures import Future
from pathlib import Path
from threading import Event, Thread
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_nearline import chosen_edits, intra_candidates, seam_risk, strong_acoustic_choice, text_hash
from live_journal import JournalWriter, read_prefix
from live_session import LiveSession
from live_boundary_review import choose_with_context


class NearlineRevisionTests(unittest.TestCase):
    def test_short_phonetic_revision_is_bound_to_source_hash(self):
        segment = {'segment_id': 'seg1', 'raw_asr_text': '请把资料交给他确认',
                   'text': '请把资料交给他确认', 'text_revision': 0}
        candidates = intra_candidates(segment, '请把资料交给她确认', None)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['source_fragment'], '他')
        edits = chosen_edits(candidates[0], '她', {'seg1': segment})
        self.assertEqual(edits, [{'segment_id': 'seg1', 'previous_revision': 0,
            'revision': 1, 'before_sha256': text_hash(segment['text']),
            'text': '请把资料交给她确认'}])
        self.assertEqual(segment['raw_asr_text'], '请把资料交给他确认')

    def test_context_alone_cannot_create_candidate(self):
        segment = {'segment_id': 'seg1', 'raw_asr_text': '请把资料交给他确认'}
        self.assertEqual(intra_candidates(segment, '请把资料交给他确认', None), [])
        self.assertEqual(intra_candidates(segment, '请把资料交给李确认', None), [])

    def test_completed_choice_persists_before_v2_event_and_replays(self):
        segment = {'segment_id': 'seg1', 'raw_asr_text': '请把资料交给他确认',
                   'text': '请把资料交给他确认', 'text_revision': 0}
        candidate = intra_candidates(segment, '请把资料交给她确认', None)[0]
        completed = Future(); completed.set_result({'choices': {'0': '1'}})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'live_transcript.journal.v2.jsonl'
            with JournalWriter(path) as journal:
                session = LiveSession.__new__(LiveSession)
                session.review_executor = object()
                session.review_future = completed
                session.review_batch = [candidate]
                session.review_pending = []
                session.recent_segments = {'seg1': segment}
                session.journal = journal
                session.session_id = 'session'
                session.contract_version = 2
                session.event_seq = 0
                session.review_metrics = {'text_revisions': 0}
                output = io.StringIO()
                with redirect_stdout(output):
                    session._poll_review()
            event = json.loads(output.getvalue())
            self.assertEqual(event['schema_version'], 'live.event.v2')
            self.assertEqual(event['kind'], 'text_revision')
            self.assertEqual(read_prefix(path)['entries'][0]['payload']['schema_version'],
                             'live.text_revision.v1')
            self.assertEqual(segment['text'], '请把资料交给她确认')

    def test_fast_path_needs_heard_phrase_and_large_context_margin(self):
        candidate = {'kind': 'seam', 'source_fragment': '案',
            'observed_phrases': ['方案'], 'lexical_candidates': [
                {'text': '方案', 'source': 'acoustic_window', 'phonetic_cost': 0,
                 'text_score': -10},
                {'text': '方言', 'source': 'general_lexicon', 'phonetic_cost': 0.35,
                 'text_score': -19}]}
        self.assertEqual(strong_acoustic_choice(candidate), '方案')
        candidate['lexical_candidates'][1]['text_score'] = -12
        self.assertIsNone(strong_acoustic_choice(candidate))
        candidate['lexical_candidates'][1]['text_score'] = -19
        candidate['lexical_candidates'][0]['source'] = 'general_lexicon'
        self.assertIsNone(strong_acoustic_choice(candidate))

    def test_slow_context_choice_can_be_cancelled_without_blocking_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner = root / 'slow-runner'
            runner.write_text('#!/bin/sh\nexec sleep 10\n')
            runner.chmod(0o700)
            model = root / 'model.gguf'; model.write_bytes(b'fixture')
            cancel = Event(); result = []
            item = {'left_context': '讨论', 'right_context': '细节',
                    'source_fragment': '案', 'observed_phrases': ['方案'],
                    'lexical_candidates': [{'text': '方案', 'phonetic_cost': 0}]}
            def run():
                try:
                    choose_with_context([item], llama=runner, model=model,
                                        timeout_seconds=8, cancel_event=cancel)
                except RuntimeError as error:
                    result.append(str(error))
            thread = Thread(target=run)
            thread.start(); time.sleep(0.2); cancel.set(); thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(result, ['Context chooser cancelled'])

    def test_seam_budget_is_spent_on_bound_tail_or_preview_length_disagreement(self):
        class Lexicon:
            def likely_bound_final(self, char):
                return char == '方'
        lexicon = Lexicon()
        self.assertTrue(seam_risk('讨论方。', '案细节', '案细节', lexicon))
        self.assertTrue(seam_risk('讨论已经结束。', '案细节', '方案细节', lexicon))
        self.assertFalse(seam_risk('讨论已经结束。', '案细节', '案细节', lexicon))


if __name__ == '__main__':
    unittest.main()
