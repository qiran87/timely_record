"""Cross-model lexical scores must not depend on punctuation or speaker labels."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_asr_probe_report import comparable, reference_text, render


class LiveAsrProbeReportTests(unittest.TestCase):
    def test_reference_speaker_headers_are_excluded_and_punctuation_is_neutral(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'reference.md'
            path.write_text('[00:00 - 00:02] 男性 A\n甲方说：可以。\n\n'
                            '[00:02 - 00:03] 女性 B\nEPC？\n', encoding='utf-8')
            reference = reference_text(path)
            self.assertEqual(comparable(reference), comparable('甲方说可以EPC'))
            report = {'model_id': 'fixture', 'whole_spans': [
                {'start_ms': 0, 'end_ms': 3000, 'text': '甲方说可以，EPC。',
                 'decode_ms': 1}], 'rolling_candidates': []}
            _markdown, metrics = render(report, reference, False)
            self.assertEqual(metrics['reference_distance'], 0)
            self.assertFalse(metrics['punctuation_scored'])
            self.assertFalse(metrics['speaker_identity_scored'])

    def test_unexpected_script_hallucination_counts_as_insertions(self):
        report = {'model_id': 'fixture', 'whole_spans': [
            {'start_ms': 0, 'end_ms': 1000, 'text': '可以сть', 'decode_ms': 1}],
            'rolling_candidates': []}
        _markdown, metrics = render(report, '可以', False)
        self.assertEqual(metrics['reference_distance'], 3)
        self.assertEqual(metrics['candidate_length'], 5)


if __name__ == '__main__':
    unittest.main()
