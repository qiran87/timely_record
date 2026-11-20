"""Contract tests for bounded acoustic agreement at a hard cut."""
import unittest

from src.live_context_review import (apply_revision, propose_revision,
                                     propose_local_seam_revision, speaker_gate)
from src.live_context_probe import project


def pair():
    left = {'id': 'a', 'session_id': 's', 'capture_index': 1,
            'text': '今天我们要讨论那个。', 'speaker_status': 'assigned',
            'speaker_ids': ['speaker_1'], 'canonical_sample_start': 0,
            'canonical_sample_end': 128000, 'text_revision': 0}
    right = {'id': 'b', 'session_id': 's', 'capture_index': 1,
             'text': '法对后面的事情。', 'speaker_status': 'assigned',
             'speaker_ids': ['speaker_1'], 'canonical_sample_start': 128000,
             'canonical_sample_end': 256000, 'text_revision': 0}
    return left, right


class ContextReviewTests(unittest.TestCase):
    def test_two_consistent_audio_windows_revise_one_seam_atomically(self):
        left, right = pair()
        first = '今天我们要讨论那个新的方案了'
        second = first + '后面的事情'
        proposal = propose_revision(left, right, first, second)
        self.assertIsNotNone(proposal)
        revised = apply_revision([left, right], proposal)
        self.assertEqual([s['text'] for s in revised],
                         ['今天我们要讨论那个', '新的方案了后面的事情。'])
        self.assertEqual([s['text_revision'] for s in revised], [1, 1])
        self.assertEqual(left['text'], '今天我们要讨论那个。')
        self.assertIsNone(apply_revision(revised, proposal))

    def test_conflicting_audio_or_speaker_evidence_abstains(self):
        left, right = pair()
        current = '今天我们要讨论那个新的方案了后面的事情'
        self.assertIsNone(propose_revision(left, right, '今天我们要讨论那个别的方案了', current))
        right['speaker_ids'] = ['speaker_2']
        self.assertIsNone(propose_revision(left, right, current, current))

    def test_uncertain_right_gate_preserves_acoustic_attribution(self):
        left, right = pair()
        right['speaker_status'], right['speaker_ids'] = 'unknown', []
        self.assertIsNone(speaker_gate(left, right))
        self.assertEqual(speaker_gate(left, right, policy='uncertain_right_v1'),
                         'unassigned_right')
        proposal = propose_revision(left, right,
            '今天我们要讨论那个新的方案了',
            '今天我们要讨论那个新的方案了后面的事情',
            speaker_policy='uncertain_right_v1')
        self.assertEqual(proposal['speaker_gate'], 'unassigned_right')
        left['speaker_status'], left['speaker_ids'] = 'unknown', []
        right['speaker_status'], right['speaker_ids'] = 'assigned', ['speaker_1']
        self.assertIsNone(speaker_gate(left, right, policy='uncertain_right_v1'))
        left['speaker_status'], left['speaker_ids'] = 'assigned', ['speaker_1']
        right['speaker_status'], right['speaker_ids'] = 'overlap', ['speaker_1', 'speaker_2']
        self.assertEqual(speaker_gate(left, right, policy='uncertain_right_v1'),
                         'right_overlap_contains_left')
        left['speaker_status'], left['speaker_ids'] = 'overlap', ['speaker_1', 'speaker_3']
        right['speaker_ids'] = ['speaker_1', 'speaker_2', 'speaker_3']
        self.assertIsNone(speaker_gate(left, right, policy='uncertain_right_v1'))

    def test_partial_word_disagreement_never_replaces_a_stable_phrase(self):
        left, right = pair()
        prior = '今天我们要讨论那个新的方案了后面的事情'
        # The newer window omits the final character of the prior phrase.
        newer = '今天我们要讨论那个新的方案后面的事情'
        self.assertIsNone(propose_revision(left, right, prior, newer))

    def test_projection_does_not_treat_one_window_as_confirmed(self):
        left, right = pair()
        source = {'source_kind': 'live_microphone', 'segments': [left, right],
                  'capture_sessions': [{'capture_index': 1, 'session_id': 's'}]}
        rows = [{'seam_ms': 8000, 'windows': {
            '1': {'text': '今天我们要讨论那个新的方案了', 'decode_ms': 5},
            '2': {'text': '今天我们要讨论那个新的方案了后面的事情', 'decode_ms': 6},
            '3': {'text': '今天我们要讨论那个新的方案了后面的事情', 'decode_ms': 7}}}]
        one, m1 = project(source, rows, 1)
        two, m2 = project(source, rows, 2)
        self.assertEqual(m1['accepted_count'], 0)
        self.assertEqual(m2['accepted_count'], 1)
        self.assertEqual(one['segments'][1]['text'], right['text'])
        self.assertEqual(two['segments'][1]['text'], '新的方案了后面的事情。')

    def test_local_audio_island_survives_unrelated_later_disagreement(self):
        left, right = pair()
        left['text'], right['text'] = '我们讨论方案要点。', '然后安排甲组执行。'
        first = '我们讨论方案细要点然后另作安排'
        second = '我们讨论方案细要点然后安排乙组执行'
        proposal = propose_local_seam_revision(left, right, first, second)
        self.assertIsNotNone(proposal)
        revised = apply_revision([left, right], proposal)
        self.assertEqual(''.join(s['text'] for s in revised),
                         '我们讨论方案细要点然后安排甲组执行。')
        self.assertIsNone(propose_local_seam_revision(
            left, right, first, '我们讨论方案别的要点然后安排乙组执行'))
        right['speaker_ids'] = ['speaker_2']
        self.assertIsNone(propose_local_seam_revision(left, right, first, second))


if __name__ == '__main__':
    unittest.main()
