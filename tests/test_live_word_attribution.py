import sys
from pathlib import Path
import unittest
from hashlib import sha256

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_word_attribution import (align_text_bytes, attribute_words,
    split_source_spans, validate_span_edit, rebase_edge_spans,
    recover_rebased_edge_acoustic, is_monotonic_speaker_refinement)


class AttributionTests(unittest.TestCase):
    def test_utf8_punctuation_and_ambiguous_boundary_preserve_text(self):
        text = '甲乙丙，丁戊己。'
        tokens = [{'text': char, 'sample_start': i*1600, 'sample_end': (i+1)*1600}
                  for i, char in enumerate('甲乙丙丁戊己')]
        runs = [{'sample_start': 0, 'sample_end': 1600, 'speaker_status': 'assigned',
                 'speaker_ids': ['speaker_1'], 'evidence_complete': True},
                {'sample_start': 1600, 'sample_end': 3200, 'speaker_status': 'unknown',
                 'speaker_ids': [], 'evidence_complete': False},
                {'sample_start': 3200, 'sample_end': 9600, 'speaker_status': 'assigned',
                 'speaker_ids': ['speaker_2'], 'evidence_complete': True}]
        spans = attribute_words(text, tokens, runs)
        self.assertEqual([x['speaker_status'] for x in spans], ['assigned', 'unknown', 'assigned'])
        self.assertEqual(b''.join(text.encode()[s['char_byte_start']:s['char_byte_end']] for s in spans), text.encode())
        self.assertEqual(spans[1]['speaker_ids'], [])

    def test_lexical_mismatch_and_zero_duration_abstain(self):
        with self.assertRaisesRegex(ValueError, 'ALIGNMENT_UNRELIABLE'):
            align_text_bytes('甲乙', [{'text': '丙', 'sample_start': 0, 'sample_end': 1600},
                                     {'text': '乙', 'sample_start': 1600, 'sample_end': 3200}])
        spans = attribute_words('甲', [{'text': '甲', 'sample_start': 10, 'sample_end': 10}], [])
        self.assertEqual(spans[0]['speaker_status'], 'unknown')

    def test_split_before_display_merge_preserves_each_source_speaker(self):
        runs = [{'sample_start': 0, 'sample_end': 3200, 'speaker_status': 'assigned',
                 'speaker_ids': ['speaker_1'], 'evidence_complete': True}]
        tokens = [{'text': '甲', 'sample_start': 0, 'sample_end': 1600},
                  {'text': '乙', 'sample_start': 1600, 'sample_end': 3200}]
        pieces = split_source_spans([{'text': '甲'}, {'text': '乙'}],
            attribute_words('甲乙', tokens, runs, merge=False))
        self.assertEqual([[s['speaker_status'] for s in part] for part in pieces],
                         [['assigned'], ['assigned']])
        one_token = [{'text': '甲乙', 'sample_start': 0, 'sample_end': 3200}]
        crossing = split_source_spans([{'text': '甲'}, {'text': '乙'}],
            attribute_words('甲乙', one_token, runs, merge=False))
        self.assertEqual([[s['speaker_status'] for s in part] for part in crossing],
                         [['unknown'], ['unknown']])

    def test_confirmation_hysteresis_guard_abstains_near_pre_boundary_word(self):
        runs = [{'sample_start': 0, 'sample_end': 4000, 'speaker_status': 'assigned',
                 'speaker_ids': ['speaker_1'], 'evidence_complete': True}]
        spans = attribute_words('甲', [{'text': '甲', 'sample_start': 2400,
                                       'sample_end': 4000}], runs,
                                turn_boundaries=(5000,), boundary_guard_ms=160)
        self.assertEqual(spans[0]['speaker_status'], 'unknown')

    def test_short_asr_subword_joins_within_source_but_not_across_sources(self):
        tokens = [{'text': '甲', 'sample_start': 0, 'sample_end': 960},
                  {'text': '乙', 'sample_start': 960, 'sample_end': 2880}]
        runs = [{'sample_start': 0, 'sample_end': 2880, 'speaker_status': 'assigned',
                 'speaker_ids': ['speaker_1'], 'evidence_complete': True}]
        joined = attribute_words('甲乙', tokens, runs, group_short_asr_tokens=True)
        self.assertEqual([(s['speaker_status'], s['char_byte_end']) for s in joined],
                         [('assigned', 6)])
        separate = attribute_words('甲乙', tokens, runs, group_short_asr_tokens=True,
                                   source_byte_boundaries=(3,), merge=False)
        self.assertEqual([s['speaker_status'] for s in separate], ['unknown', 'assigned'])

    def test_short_unknown_gap_with_same_speaker_flanks_can_keep_supported_token(self):
        runs = [
            {'sample_start': 0, 'sample_end': 230*16, 'speaker_status': 'assigned',
             'speaker_ids': ['speaker_1'], 'evidence_complete': True},
            {'sample_start': 230*16, 'sample_end': 650*16, 'speaker_status': 'unknown',
             'speaker_ids': [], 'evidence_complete': False},
            {'sample_start': 650*16, 'sample_end': 1000*16, 'speaker_status': 'assigned',
             'speaker_ids': ['speaker_1'], 'evidence_complete': True},
        ]
        token = [{'text': '甲', 'sample_start': 0, 'sample_end': 400*16}]
        spans = attribute_words('甲', token, runs, same_speaker_bridge_ms=500)
        self.assertEqual((spans[0]['speaker_status'], spans[0]['speaker_ids'],
                          spans[0]['time_evidence']),
                         ('assigned', ['speaker_1'], 'bridged_acoustic'))
        changed = [dict(run) for run in runs]
        changed[-1]['speaker_ids'] = ['speaker_2']
        self.assertEqual(attribute_words('甲', token, changed,
                         same_speaker_bridge_ms=500)[0]['speaker_status'], 'unknown')
        changed = [dict(run) for run in runs]
        changed[1]['speaker_status'] = 'overlap'
        self.assertNotEqual(attribute_words('甲', token, changed,
                            same_speaker_bridge_ms=500)[0]['speaker_status'], 'assigned')
        self.assertEqual(attribute_words('甲', [{'text': '甲', 'sample_start': 240*16,
            'sample_end': 400*16}], runs, same_speaker_bridge_ms=500)[0]['speaker_status'],
            'unknown')
        self.assertEqual(attribute_words('甲', token, runs, same_speaker_bridge_ms=300)[0]
                         ['speaker_status'], 'unknown')

    def test_atomic_span_validation_rejects_missing_bytes_and_stale_text(self):
        segment = {'segment_id': 'seg1', 'text': '甲乙', 'text_revision': 0,
                   'speaker_span_revision': 0, 'canonical_sample_start': 0,
                   'canonical_sample_end': 16000}
        base = {'segment_id': 'seg1', 'previous_revision': 0, 'revision': 1,
                'base_text_revision': 0, 'base_text_sha256': sha256('甲乙'.encode()).hexdigest(),
                'spans': [{'char_byte_start': 0, 'char_byte_end': 3,
                           'canonical_sample_start': 0, 'canonical_sample_end': 8000,
                           'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                           'time_evidence': 'aligned_acoustic'},
                          {'char_byte_start': 3, 'char_byte_end': 6,
                           'canonical_sample_start': 8000, 'canonical_sample_end': 16000,
                           'speaker_status': 'unknown', 'speaker_ids': [],
                           'time_evidence': 'abstained'}]}
        validate_span_edit(segment, base)
        stale = dict(base, base_text_sha256='0'*64)
        with self.assertRaisesRegex(ValueError, 'SPAN_REVISION_CONFLICT'):
            validate_span_edit(segment, stale)
        missing = dict(base, spans=base['spans'][:1])
        with self.assertRaisesRegex(ValueError, 'SPAN_REVISION_INVALID'):
            validate_span_edit(segment, missing)

    def test_late_edge_text_revision_carries_only_unchanged_acoustic_spans(self):
        old = '甲乙。'
        original = [{'char_byte_start': 0, 'char_byte_end': len(old.encode()),
                     'canonical_sample_start': 1600, 'canonical_sample_end': 8000,
                     'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                     'time_evidence': 'aligned_acoustic'}]
        removed = rebase_edge_spans(old, '甲乙', original, 0, 16000)
        self.assertEqual(removed[0]['char_byte_end'], len('甲乙'.encode()))
        inserted = rebase_edge_spans(old, '丙甲乙。', original, 0, 16000)
        self.assertEqual([(span['speaker_status'], span['char_byte_start'],
                           span['char_byte_end']) for span in inserted],
                         [('unknown', 0, 3), ('assigned', 3, len('丙甲乙。'.encode()))])
        segment = {'segment_id': 's', 'text': '丙甲乙。', 'text_revision': 1,
                   'speaker_span_revision': 1, 'session_sample_end': 16000}
        validate_span_edit(segment, {'segment_id': 's', 'previous_revision': 1,
            'revision': 2, 'base_text_revision': 1,
            'base_text_sha256': sha256(segment['text'].encode()).hexdigest(),
            'spans': inserted})
        self.assertIsNone(rebase_edge_spans('甲乙', '甲丙乙', original, 0, 16000))

    def test_late_short_edge_insertion_requires_its_own_acoustic_evidence(self):
        old = '甲乙。'
        original = [{'char_byte_start': 0, 'char_byte_end': len(old.encode()),
                     'canonical_sample_start': 3000, 'canonical_sample_end': 12000,
                     'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                     'time_evidence': 'aligned_acoustic'}]
        spans = rebase_edge_spans(old, '丙甲乙。', original, 0, 16000)
        runs = [{'sample_start': 0, 'sample_end': 16000,
                 'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                 'evidence_complete': True}]
        recovered, changed = recover_rebased_edge_acoustic(old, '丙甲乙。', spans, runs)
        self.assertTrue(changed)
        self.assertEqual((recovered[0]['speaker_status'], recovered[0]['speaker_ids'],
                          recovered[0]['time_evidence']),
                         ('assigned', ['speaker_1'], 'bridged_acoustic'))
        self.assertEqual(recovered[1], spans[1])
        appended = rebase_edge_spans(old, old + '丙', original, 0, 16000)
        append_result, append_changed = recover_rebased_edge_acoustic(old, old + '丙',
            appended, runs)
        self.assertTrue(append_changed)
        self.assertEqual(append_result[-1]['speaker_ids'], ['speaker_1'])
        self.assertEqual(recover_rebased_edge_acoustic(old, '丙甲乙。', spans, [])[1], False)
        competing = [dict(runs[0], speaker_ids=['speaker_2'])]
        self.assertFalse(recover_rebased_edge_acoustic(old, '丙甲乙。', spans, competing)[1])
        overlapping = [dict(runs[0], speaker_status='overlap', speaker_ids=[])]
        self.assertFalse(recover_rebased_edge_acoustic(old, '丙甲乙。', spans, overlapping)[1])
        incomplete = [dict(runs[0], evidence_complete=False)]
        self.assertFalse(recover_rebased_edge_acoustic(old, '丙甲乙。', spans, incomplete)[1])
        long_gap = rebase_edge_spans(old, '丙甲乙。', original, 0, 16000)
        long_gap[0]['canonical_sample_end'] = 8000
        self.assertFalse(recover_rebased_edge_acoustic(old, '丙甲乙。', long_gap, runs)[1])
        many = rebase_edge_spans(old, '丙丁戊甲乙。', original, 0, 16000)
        self.assertFalse(recover_rebased_edge_acoustic(old, '丙丁戊甲乙。', many, runs)[1])
        ambiguous = rebase_edge_spans('甲', '甲甲', [dict(original[0],
            char_byte_end=3)], 0, 16000)
        self.assertFalse(recover_rebased_edge_acoustic('甲', '甲甲', ambiguous, runs)[1])

    def test_edge_recovery_is_invariant_to_time_word_and_speaker_identity(self):
        for base, old, added, speaker in (
                (0, '甲乙', '丙', 'speaker_1'),
                (40 * 16000, '丁戊', '己', 'speaker_4'),
                (600 * 16000, '春夏', '秋', 'speaker_2')):
            with self.subTest(base=base, old=old, speaker=speaker):
                original = [{'char_byte_start': 0, 'char_byte_end': len(old.encode()),
                    'canonical_sample_start': base + 2880,
                    'canonical_sample_end': base + 12000,
                    'speaker_status': 'assigned', 'speaker_ids': [speaker],
                    'time_evidence': 'aligned_acoustic'}]
                new = added + old
                spans = rebase_edge_spans(old, new, original, base, base + 16000)
                runs = [{'sample_start': base, 'sample_end': base + 16000,
                    'speaker_status': 'assigned', 'speaker_ids': [speaker],
                    'evidence_complete': True}]
                recovered, changed = recover_rebased_edge_acoustic(old, new, spans, runs)
                self.assertTrue(changed)
                self.assertEqual(recovered[0]['speaker_ids'], [speaker])

    def test_tail_refresh_only_promotes_unknown_bytes(self):
        old = [{'char_byte_start': 0, 'char_byte_end': 3,
                'speaker_status': 'assigned', 'speaker_ids': ['speaker_1']},
               {'char_byte_start': 3, 'char_byte_end': 6,
                'speaker_status': 'unknown', 'speaker_ids': []}]
        good = [old[0], {**old[1], 'speaker_status': 'assigned',
                         'speaker_ids': ['speaker_1']}]
        bad = [{**old[0], 'speaker_ids': ['speaker_2']}, good[1]]
        self.assertTrue(is_monotonic_speaker_refinement(old, good))
        self.assertFalse(is_monotonic_speaker_refinement(old, bad))
        self.assertFalse(is_monotonic_speaker_refinement(old, old))


if __name__ == '__main__':
    unittest.main()
