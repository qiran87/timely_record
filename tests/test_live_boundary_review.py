import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.boundary_lexical import LexicalRanker, bridge_difference, phonetic_distance
from src.live_boundary_review import choose_with_context, local_candidates, select_boundaries


class BoundaryReviewTest(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('jieba') and
                         importlib.util.find_spec('pypinyin'), 'optional review dependencies')
    def test_indexed_candidates_and_rank_match_exhaustive_rule(self):
        ranker = LexicalRanker()
        samples = [('工程', '二期', '招标'), ('公告', '发布', '时间'),
                   ('设计', '一是', '方案'), ('项目管理', '需要', '完成'),
                   ('中华人民共和国', '', ''), ('座位', '请到', '上')]

        def exhaustive(source):
            return {word for word, _ in ranker.by_size.get(len(source), ())
                    if phonetic_distance(word, source) <= 0.9}

        for source, left, right in samples:
            with self.subTest(source=source):
                self.assertEqual(ranker.phonetic_candidates(source), exhaustive(source))
                actual = ranker.rank([source], left, right)
                with patch.object(ranker, 'phonetic_candidates', side_effect=exhaustive):
                    expected = ranker.rank([source], left, right)
                self.assertEqual(actual, expected)
        # The live review often compares two independent ASR observations.
        heard = ['工程', '工成']
        actual = ranker.rank(heard, '二期', '招标')
        with patch.object(ranker, 'phonetic_candidates', side_effect=exhaustive):
            expected = ranker.rank(heard, '二期', '招标')
        self.assertEqual(actual, expected)

    @unittest.skipUnless(importlib.util.find_spec('pypinyin'), 'optional review dependency')
    def test_phonetic_channel_rejects_unheard_syllables(self):
        self.assertEqual(phonetic_distance('座位', '坐位'), 0)
        self.assertEqual(phonetic_distance('座位', '座位们'), float('inf'))
        self.assertEqual(phonetic_distance('座位', '汽车'), float('inf'))

    def test_bridge_requires_local_unique_anchors(self):
        change = bridge_difference('以后我们还有', '的机会继续', '我们还有做事的机会')
        self.assertIsNotNone(change)
        self.assertEqual(change['acoustic_fragment'], '做事')
        self.assertIsNone(bridge_difference('我们还有还有', '的机会机会', '还有的机会'))

    def test_budget_zero_and_session_boundary(self):
        spans = [{'session_id': 'a', 'segment_id': str(i),
                  'wav_sample_end': (i + 1) * 8 * 48000}
                 for i in range(4)]
        transcript = {'segments': [{'session_id': 'a', 'id': str(i),
            'canonical_sample_start': i * 8 * 16000,
            'canonical_sample_end': (i + 1) * 8 * 16000,
            'raw_asr_text': '测试', 'speaker_status': 'unknown'} for i in range(4)]}
        archive = {'sessions': [{'session_id': 'a', 'capture_index': 1,
            'output_sample_start': 0, 'output_sample_end': 4 * 8 * 48000}]}
        mapping = {'mapped_segments': spans}
        self.assertEqual(select_boundaries(mapping, transcript, archive, max_boundaries=0), [])
        self.assertEqual(select_boundaries(mapping, transcript, archive,
                         max_audio_seconds_per_minute=7), [])
        self.assertEqual(len(select_boundaries(mapping, transcript, archive,
                             max_audio_seconds_per_minute=8)), 1)
        spans[2]['session_id'] = 'b'
        self.assertEqual(len(select_boundaries(mapping, transcript, archive,
                             max_audio_seconds_per_minute=24)), 1)
        long_spans = [{'session_id': 'a', 'segment_id': str(i),
                       'wav_sample_end': (i + 1) * 8 * 48000}
                      for i in range(24)]
        long_transcript = {'segments': [{'session_id': 'a', 'id': str(i),
            'canonical_sample_start': i * 8 * 16000,
            'canonical_sample_end': (i + 1) * 8 * 16000,
            'raw_asr_text': '测试', 'speaker_status': 'unknown'} for i in range(24)]}
        long_archive = {'sessions': [{'session_id': 'a', 'capture_index': 1,
            'output_sample_start': 0, 'output_sample_end': 24 * 8 * 48000}]}
        spread = select_boundaries({'mapped_segments': long_spans}, long_transcript,
                                   long_archive, max_boundaries=3)
        self.assertEqual([row['boundary_canonical_sample'] // (60 * 16000)
                          for row in spread], [0, 1, 2])

    @unittest.skipUnless(importlib.util.find_spec('pypinyin'), 'optional review dependency')
    def test_context_model_requires_two_compatible_audio_windows(self):
        item = {'left_raw_text': '我们还有', 'right_raw_text': '位可以坐'}
        first = {'source_fragment': '', 'acoustic_fragment': '座',
                 'left_anchor': '还有', 'right_anchor': '位可以', 'anchor_score': 4}
        second = {'source_fragment': '', 'acoustic_fragment': '坐',
                  'left_anchor': '还有', 'right_anchor': '位可以', 'anchor_score': 4}
        class Ranker:
            def rank(self, observed, left, right):
                return [{'text': '座位'}]
        with patch('src.live_boundary_review.bridge_difference', side_effect=[first, None]):
            one = local_candidates(item, ['a', 'b'], Ranker())
        self.assertEqual(one['status'], 'no_acoustic_agreement')
        with patch('src.live_boundary_review.bridge_difference', side_effect=[first, second]):
            both = local_candidates(item, ['a', 'b'], Ranker())
        self.assertEqual(both['status'], 'proposed_not_verified')
        self.assertEqual(both['observed_phrases'], ['座位', '坐位'])
        self.assertEqual(both['source_fragment'], '位')
        with patch('src.live_boundary_review.bridge_difference', side_effect=[first, second]):
            punctuated = local_candidates(item, ['座。位', '坐，位'], Ranker())
        self.assertEqual(punctuated['status'], 'no_bounded_acoustic_phrase')

    def test_grammar_response_accepts_only_exact_options(self):
        row = {'left_context': '还有', 'right_context': '的机会',
               'source_fragment': '', 'observed_phrases': ['做事'],
               'lexical_candidates': [{'text': '做事', 'phonetic_cost': 0.0}]}
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / 'model'; model.write_bytes(b'm')
            llama = Path(directory) / 'llama'; llama.write_bytes(b'r')
            with patch('src.live_boundary_review.subprocess.run') as run:
                run.return_value.returncode = 0
                run.return_value.stdout = '{"0":"0"} [end of text]\n'
                result = choose_with_context([row], llama=llama, model=model)
                self.assertEqual(result['choices'], {'0': '0'})
                run.return_value.stdout = '{"0":"99"} [end of text]'
                with self.assertRaises(ValueError):
                    choose_with_context([row], llama=llama, model=model)


if __name__ == '__main__':
    unittest.main()
