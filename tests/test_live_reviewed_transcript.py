import copy
from hashlib import sha256
import unittest

from src.live_reviewed_transcript import (
    TranscriptRevisionError, apply_approved_boundary_edits,
    automatic_boundary_decisions)


def digest(text):
    return sha256(text.encode()).hexdigest()


class ReviewedTranscriptTests(unittest.TestCase):
    def fixture(self):
        segments = [
            {'session_id': 'session-a', 'id': 'a', 'canonical_sample_start': 0,
             'canonical_sample_end': 128000, 'raw_asr_text': '这里有。', 'text': '这里有。'},
            {'session_id': 'session-a', 'id': 'b', 'canonical_sample_start': 128000,
             'canonical_sample_end': 160000, 'raw_asr_text': '位可以坐', 'text': '位可以坐'},
        ]
        transcript = {'text_input_hash': 'a' * 64, 'segments': segments}
        review = {'schema_version': 'live.boundary_review.experimental.v1',
                  'status': 'completed', 'automatic_text_edits': 0,
                  'review_id': 'b' * 64, 'parent_run_id': 'parent',
                  'parent_text_input_hash': 'a' * 64,
                  'candidates': [{'session_id': 'session-a',
                      'boundary_canonical_sample': 128000,
                      'left_segment_id': 'a', 'right_segment_id': 'b',
                      'status': 'proposed_not_verified',
                      'context_status': 'proposed_not_verified',
                      'source_fragment': '位', 'context_choice': '座位',
                      'left_raw_sha256': digest('这里有。'),
                      'right_raw_sha256': digest('位可以坐'),
                      'lexical_candidates': [{'text': '座位'}]}]}
        approval = {'schema_version': 'live.boundary_approval.v1',
                    'review_id': 'b' * 64, 'parent_run_id': 'parent',
                    'parent_text_input_hash': 'a' * 64,
                    'decisions': [{'session_id': 'session-a',
                        'boundary_canonical_sample': 128000,
                        'left_segment_id': 'a', 'right_segment_id': 'b',
                        'left_raw_sha256': digest('这里有。'),
                        'right_raw_sha256': digest('位可以坐'),
                        'remove_left_punctuation': '。',
                        'replace_right_prefix': '位', 'with_candidate': '座位'}]}
        return transcript, review, approval

    def test_approved_edit_preserves_raw_and_records_sources(self):
        transcript, review, approval = self.fixture()
        revised, ledger = apply_approved_boundary_edits(transcript, review, approval)
        self.assertEqual([item['text'] for item in revised], ['这里有', '座位可以坐'])
        self.assertEqual(''.join(item['text'] for item in revised), '这里有座位可以坐')
        self.assertEqual([item['raw_asr_text'] for item in revised],
                         ['这里有。', '位可以坐'])
        self.assertEqual(transcript['segments'][0]['text'], '这里有。')
        self.assertEqual(ledger[0]['review_id'], review['review_id'])

    def test_rejects_stale_source_or_unreviewed_candidate(self):
        transcript, review, approval = self.fixture()
        stale = copy.deepcopy(approval)
        stale['decisions'][0]['right_raw_sha256'] = '0' * 64
        with self.assertRaises(TranscriptRevisionError):
            apply_approved_boundary_edits(transcript, review, stale)
        invented = copy.deepcopy(approval)
        invented['decisions'][0]['with_candidate'] = '坐位'
        with self.assertRaises(TranscriptRevisionError):
            apply_approved_boundary_edits(transcript, review, invented)
        missing = copy.deepcopy(review)
        missing['candidates'][0]['context_status'] = 'abstained'
        with self.assertRaises(TranscriptRevisionError):
            apply_approved_boundary_edits(transcript, missing, approval)

    def test_auto_selects_only_two_window_context_supported_seams(self):
        transcript, review, approval = self.fixture()
        row = review['candidates'][0]
        row['acoustic_decodes'] = ['这里有座位可以坐', '有座位可以坐']
        row['observed_phrases'] = ['座位']
        row['lexical_candidates'] = [{'text': '座位', 'phonetic_cost': 0.35}]
        row['left_raw_sha256'] = digest('这里有。')
        row['right_raw_sha256'] = digest('位可以坐')
        self.assertEqual(automatic_boundary_decisions(transcript, review), approval['decisions'])
        weak = copy.deepcopy(review)
        weak['candidates'][0]['acoustic_decodes'] = ['这里有座位可以坐']
        self.assertEqual(automatic_boundary_decisions(transcript, weak), [])
        stale = copy.deepcopy(review)
        stale['candidates'][0]['right_raw_sha256'] = '0' * 64
        self.assertEqual(automatic_boundary_decisions(transcript, stale), [])
        unsupported = copy.deepcopy(review)
        unsupported['candidates'][0]['lexical_candidates'][0]['phonetic_cost'] = 0.7
        self.assertEqual(automatic_boundary_decisions(transcript, unsupported), [])


if __name__ == '__main__':
    unittest.main()
