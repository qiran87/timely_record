import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_overlap_text_review import propose_clean_word_substitutions


class OverlapTextReviewTests(unittest.TestCase):
    def test_two_redecodes_can_replace_only_a_clean_word(self):
        text = '甲乙丙丁戊己庚'
        tokens = [{'text': char, 'sample_start': i*1600,
                   'sample_end': (i+1)*1600} for i, char in enumerate(text)]
        clean = [{'sample_start': 0, 'sample_end': 7*1600,
                  'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                  'evidence_complete': True}]
        candidate = '甲乙丙辛戊己庚'
        revised, retimed, audit = propose_clean_word_substitutions(
            text, tokens, clean, candidate, candidate)
        self.assertEqual(revised, candidate)
        self.assertEqual(retimed[3]['text'], '辛')
        self.assertEqual(len(audit), 1)
        self.assertEqual(propose_clean_word_substitutions(
            text, tokens, clean, candidate, text)[0], text)
        mixed = [dict(clean[0], sample_end=3*1600),
                 {'sample_start': 3*1600, 'sample_end': 4*1600,
                  'speaker_status': 'overlap', 'speaker_ids': [],
                  'evidence_complete': True},
                 dict(clean[0], sample_start=4*1600)]
        self.assertEqual(propose_clean_word_substitutions(
            text, tokens, mixed, candidate, candidate)[0], text)

    def test_negation_and_ambiguous_context_are_untouched(self):
        text = '甲乙不丁戊己庚'
        tokens = [{'text': char, 'sample_start': i*1600,
                   'sample_end': (i+1)*1600} for i, char in enumerate(text)]
        runs = [{'sample_start': 0, 'sample_end': 7*1600,
                 'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                 'evidence_complete': True}]
        self.assertEqual(propose_clean_word_substitutions(
            text, tokens, runs, '甲乙无丁戊己庚', '甲乙无丁戊己庚')[0], text)


if __name__ == '__main__':
    unittest.main()
