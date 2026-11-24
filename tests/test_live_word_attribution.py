import sys
from pathlib import Path
import unittest
from hashlib import sha256

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_word_attribution import (align_text_bytes, attribute_words,
    split_source_spans, validate_span_edit, rebase_edge_spans,
    rebase_edge_spans_with_tokens, refine_unknown_spans,
    recover_rebased_edge_acoustic, is_monotonic_speaker_refinement,
    refine_bilateral_overlap_seams)


class AttributionTests(unittest.TestCase):
    def test_bilateral_overlap_requires_acoustic_anchors_and_unique_seam(self):
        # Generic repeated phrase: the first copy finishes with A while B
        # begins speaking; the second copy ends in a confirmed B token.
        text = '甲乙丙甲乙丙'
        states = [('assigned', 'speaker_1'), ('assigned', 'speaker_1'),
                  ('unknown', None), ('overlap', None), ('unknown', None),
                  ('assigned', 'speaker_2')]
        spans = []
        for i, (state, owner) in enumerate(states):
            spans.append({'char_byte_start': i*3, 'char_byte_end': (i+1)*3,
                          'canonical_sample_start': i*100*16,
                          'canonical_sample_end': (i+1)*100*16,
                          'speaker_status': state,
                          'speaker_ids': [owner] if owner else [],
                          'time_evidence': 'aligned_acoustic' if owner or state == 'overlap' else 'abstained'})
        runs = [dict(sample_start=a*16, sample_end=b*16,
                     speaker_status=status, speaker_ids=[owner] if owner else [],
                     evidence_complete=True)
                for a,b,status,owner in ((0,250,'assigned','speaker_1'),
                                         (250,500,'overlap',None),
                                         (500,750,'assigned','speaker_2'))]
        result, count = refine_bilateral_overlap_seams(text, spans, runs)
        self.assertEqual(count, 3)
        self.assertEqual([s['speaker_ids'] for s in result],
                         [['speaker_1']]*3 + [['speaker_2']]*3)
        no_overlap = [run for run in runs if run['speaker_status'] != 'overlap']
        self.assertEqual(refine_bilateral_overlap_seams(text, spans, no_overlap)[1], 0)
        self.assertEqual(refine_bilateral_overlap_seams(text, spans, runs, (9,))[1], 0)
        same_owner = [dict(span) for span in spans]
        same_owner[-1]['speaker_ids'] = ['speaker_1']
        self.assertEqual(refine_bilateral_overlap_seams(text, same_owner, runs)[1], 0)

    def test_punctuation_seam_splits_a_mixed_word_without_changing_bytes(self):
        text = '甲乙，丙丁'
        spans = [
            {'char_byte_start': a, 'char_byte_end': b,
             'canonical_sample_start': start*16, 'canonical_sample_end': end*16,
             'speaker_status': status, 'speaker_ids': ids,
             'time_evidence': 'aligned_acoustic' if ids or status == 'overlap' else 'abstained'}
            for a,b,start,end,status,ids in (
                (0,3,0,100,'assigned',['speaker_1']),
                (3,9,100,300,'overlap',[]),
                (9,12,300,400,'unknown',[]),
                (12,15,400,500,'assigned',['speaker_2']))]
        runs = [dict(sample_start=a*16, sample_end=b*16,
                     speaker_status=status, speaker_ids=ids, evidence_complete=True)
                for a,b,status,ids in ((0,200,'assigned',['speaker_1']),
                                       (200,400,'overlap',[]),
                                       (400,700,'assigned',['speaker_2']))]
        result, count = refine_bilateral_overlap_seams(text, spans, runs)
        self.assertEqual(count, 2)
        self.assertEqual([s['speaker_ids'] for s in result],
                         [['speaker_1'], ['speaker_1'], ['speaker_2'], ['speaker_2']])
        self.assertEqual(b''.join(text.encode()[s['char_byte_start']:s['char_byte_end']]
                                  for s in result), text.encode())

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

    def test_character_onsets_resolve_turn_without_moving_text(self):
        # Next-onset bounds can straddle an independently confirmed turn.
        tokens = [{'text': '甲', 'sample_start': 0, 'sample_end': 360*16},
                  {'text': '乙', 'sample_start': 360*16, 'sample_end': 420*16},
                  {'text': '丙', 'sample_start': 420*16, 'sample_end': 820*16}]
        runs = [{'sample_start': 0, 'sample_end': 220*16,
                 'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                 'evidence_complete': True},
                {'sample_start': 220*16, 'sample_end': 820*16,
                 'speaker_status': 'assigned', 'speaker_ids': ['speaker_2'],
                 'evidence_complete': True}]
        spans = attribute_words('甲乙丙', tokens, runs, merge=False,
                                turn_boundaries=(220*16,),
                                group_short_asr_tokens=True)
        self.assertEqual([s['speaker_ids'] for s in spans],
                         [['speaker_1'], ['speaker_2'], ['speaker_2']])
        self.assertEqual([s['time_evidence'] for s in spans[:2]],
                         ['aligned_acoustic', 'aligned_acoustic'])
        without_turn = attribute_words('甲乙丙', tokens, runs, merge=False,
                                       group_short_asr_tokens=True)
        self.assertEqual([s['speaker_ids'] for s in without_turn[:2]],
                         [['speaker_1'], ['speaker_2']])
        overlap_runs = [dict(runs[0]),
                        {'sample_start': 220*16, 'sample_end': 370*16,
                         'speaker_status': 'overlap', 'speaker_ids': [],
                         'evidence_complete': True},
                        {**runs[1], 'sample_start': 370*16}]
        through_overlap = attribute_words('甲乙丙', tokens, overlap_runs,
                                          merge=False, group_short_asr_tokens=True)
        self.assertEqual([s['speaker_ids'] for s in through_overlap[:2]],
                         [['speaker_1'], ['speaker_2']])
        fragmented = [
            {**overlap_runs[0], 'sample_start': a*16, 'sample_end': b*16}
            for a, b in ((0, 80), (80, 160), (160, 220))
        ] + [overlap_runs[1]] + [
            {**overlap_runs[2], 'sample_start': a*16, 'sample_end': b*16}
            for a, b in ((370, 450), (450, 530), (530, 820))
        ]
        fragmented_result = attribute_words('甲乙丙', tokens, fragmented,
                                             merge=False, group_short_asr_tokens=True)
        self.assertEqual([s['speaker_ids'] for s in fragmented_result[:2]],
                         [['speaker_1'], ['speaker_2']])
        # A long unobserved interval is not a speaker transition oracle.
        distant = [dict(overlap_runs[0]),
                   {**overlap_runs[2], 'sample_start': 600*16}]
        abstained = attribute_words('甲乙丙', tokens, distant, merge=False,
                                    group_short_asr_tokens=True)
        self.assertEqual([s['speaker_status'] for s in abstained[:2]],
                         ['unknown', 'unknown'])
        # A turn inside the onset probe, or overlapping speech, must abstain.
        changed = [dict(run) for run in runs]
        changed[0]['sample_end'] = 60*16
        changed[1]['sample_start'] = 60*16
        changed[1]['sample_end'] = 250*16
        changed.append({'sample_start': 250*16, 'sample_end': 820*16,
                        'speaker_status': 'unknown', 'speaker_ids': [],
                        'evidence_complete': False})
        unsafe = attribute_words('甲乙丙', tokens, changed, merge=False,
                                 turn_boundaries=(60*16,),
                                 group_short_asr_tokens=True)
        self.assertEqual(unsafe[0]['speaker_status'], 'unknown')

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

    def test_timed_edge_rebase_keeps_early_words_after_suffix_replacement(self):
        old, new = '甲乙丙丁。', '甲乙丙己'
        tokens = [{'text': char, 'sample_start': i*1600,
                   'sample_end': (i+1)*1600} for i, char in enumerate('甲乙丙丁')]
        span = {'char_byte_start': 0, 'char_byte_end': len(old.encode()),
                'canonical_sample_start': 0, 'canonical_sample_end': 6400,
                'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                'time_evidence': 'aligned_acoustic'}
        rebased = rebase_edge_spans_with_tokens(old, new, [span], tokens, 0, 6400)
        self.assertIsNotNone(rebased)
        self.assertEqual([part['speaker_status'] for part in rebased],
                         ['assigned', 'unknown'])
        self.assertEqual(rebased[-1]['char_byte_start'], len('甲乙丙'.encode()))
        fine = rebase_edge_spans_with_tokens(old, new, [span], tokens, 0, 6400,
                                             compact=False)
        self.assertEqual([part['char_byte_end'] for part in fine], [3, 6, 9, 12])
        self.assertIsNone(rebase_edge_spans_with_tokens(
            old, '甲乙戊丁。', [span], tokens, 0, 6400))

    def test_only_unknown_bytes_promote_after_late_acoustic_refresh(self):
        def part(a, b, status, speaker, start, end):
            return {'char_byte_start': a, 'char_byte_end': b,
                    'canonical_sample_start': start, 'canonical_sample_end': end,
                    'speaker_status': status,
                    'speaker_ids': [speaker] if speaker else [],
                    'time_evidence': 'aligned_acoustic' if speaker else 'abstained'}
        old = [part(0, 3, 'assigned', 'speaker_1', 0, 1600),
               part(3, 9, 'unknown', None, 1600, 4800)]
        new = [part(0, 3, 'unknown', None, 0, 1600),
               part(3, 6, 'assigned', 'speaker_1', 1600, 3200),
               part(6, 9, 'assigned', 'speaker_2', 3200, 4800)]
        refined = refine_unknown_spans(old, new)
        self.assertEqual([span['speaker_ids'] for span in refined],
                         [['speaker_1'], ['speaker_1'], ['speaker_2']])
        self.assertIsNone(refine_unknown_spans(old, [new[0],
            part(3, 6, 'unknown', None, 1600, 3200),
            part(6, 9, 'unknown', None, 3200, 4800)]))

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
