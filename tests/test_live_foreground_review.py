"""Foreground evidence may clarify text ownership without erasing overlap."""
import unittest
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
from threading import Event
from time import monotonic, sleep

from src.live_foreground_review import (ForegroundReviewError, PyannoteForegroundClient,
                                        needs_right_context_retry, propose_foreground_spans)


def span(start, end, status='overlap', speaker=None):
    return {'char_byte_start': 0, 'char_byte_end': 3,
            'canonical_sample_start': start * 16,
            'canonical_sample_end': end * 16,
            'speaker_status': status,
            'speaker_ids': [speaker] if speaker else [],
            'time_evidence': 'aligned_acoustic'}


def run(start, end, speaker):
    return {'sample_start': start * 16, 'sample_end': end * 16,
            'speaker_status': 'assigned', 'speaker_ids': [speaker],
            'evidence_complete': True}


def turn(start, end, label='local_a'):
    return {'sample_start': start * 16, 'sample_end': end * 16,
            'speaker': label}


class ForegroundReviewTests(unittest.TestCase):
    def test_offline_worker_ignores_build_machine_openssl_config(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'config.yaml').write_text('test: true\n')
            worker = root / 'worker.py'
            worker.write_text('import json, os\nfrom pathlib import Path\n'
                              'Path(__file__).with_name("openssl_env").write_text('
                              'os.environ.get("OPENSSL_CONF", ""))\n'
                              'print(json.dumps({"kind": "ready"}), flush=True)\n')
            previous = os.environ.get('OPENSSL_CONF')
            os.environ['OPENSSL_CONF'] = str(root / 'missing-build-config')
            try:
                client = PyannoteForegroundClient([sys.executable, str(worker)], root)
                try:
                    self.assertEqual((root / 'openssl_env').read_text(), os.devnull)
                finally:
                    client.close()
            finally:
                if previous is None:
                    os.environ.pop('OPENSSL_CONF', None)
                else:
                    os.environ['OPENSSL_CONF'] = previous

    def test_cold_start_cancels_before_pause_flush_timeout(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'config.yaml').write_text('test: true\n')
            worker = root / 'worker.py'
            worker.write_text('from pathlib import Path\nimport time\n'
                              'Path(__file__).with_name("started").write_text("ready")\n'
                              'time.sleep(30)\n')
            cancel = Event()
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(PyannoteForegroundClient,
                                     [sys.executable, str(worker)], root, cancel)
                deadline = monotonic() + 2
                while not (root / 'started').exists() and monotonic() < deadline:
                    sleep(.01)
                self.assertTrue((root / 'started').exists())
                started = monotonic()
                cancel.set()
                with self.assertRaises(ForegroundReviewError):
                    future.result(timeout=5)
                self.assertLess(monotonic() - started, 5)

    def test_right_context_retry_is_for_short_truncated_overlap_words(self):
        item = {'initial_status': 'overlap', 'start_ms': 84000, 'end_ms': 84300,
                'reason': 'insufficient_bilateral_support', 'right_support_ms': 0}
        self.assertTrue(needs_right_context_retry(item, 84800))
        self.assertFalse(needs_right_context_retry({**item, 'start_ms': 82000}, 84800))
        self.assertFalse(needs_right_context_retry({**item, 'initial_status': 'unknown'}, 84800))
        self.assertFalse(needs_right_context_retry({**item, 'right_support_ms': 200}, 84800))
        self.assertFalse(needs_right_context_retry(item, 87000))

    def test_two_sided_main_speaker_preserves_confirmed_short_reply(self):
        # Times are synthetic milliseconds, not tied to any user recording.
        words = [span(0, 300, 'assigned', 'speaker_3'),
                 span(600, 1300)]
        runs = [run(0, 300, 'speaker_3'),
                run(300, 590, 'speaker_1'),
                run(1400, 2900, 'speaker_1')]
        proposal, accepted = propose_foreground_spans(
            words, runs, [turn(0, 3000)])
        self.assertEqual(accepted, 1)
        self.assertEqual(proposal[0]['speaker_ids'], ['speaker_3'])
        self.assertEqual(proposal[1]['speaker_ids'], ['speaker_1'])
        self.assertEqual(words[1]['speaker_status'], 'overlap')

    def test_weak_independent_evidence_abstains(self):
        proposal, accepted = propose_foreground_spans(
            [span(400, 1200)], [run(1300, 2100, 'speaker_1')],
            [turn(0, 3000)])
        self.assertEqual(accepted, 0)
        self.assertEqual(proposal[0]['speaker_status'], 'overlap')

    def test_strong_main_speaker_evidence_can_pass(self):
        diagnostics = []
        proposal, accepted = propose_foreground_spans(
            [span(400, 1200)], [run(0, 390, 'speaker_1'),
                                run(1300, 2800, 'speaker_1')],
            [turn(0, 3000)], diagnostics)
        self.assertEqual(accepted, 1)
        self.assertEqual(proposal[0]['speaker_ids'], ['speaker_1'])
        self.assertEqual(diagnostics[0]['reason'], 'accepted')
        self.assertGreaterEqual(diagnostics[0]['left_support_ms'], 160)
        self.assertGreaterEqual(diagnostics[0]['right_support_ms'], 160)
        self.assertNotIn('text', diagnostics[0])

    def test_one_sided_turn_boundary_abstains(self):
        diagnostics = []
        proposal, accepted = propose_foreground_spans(
            [span(400, 1200)], [run(0, 390, 'speaker_3'),
                                run(1300, 2800, 'speaker_1')],
            [turn(0, 3000)], diagnostics)
        self.assertEqual(accepted, 0)
        self.assertEqual(proposal[0]['speaker_status'], 'overlap')
        self.assertEqual(diagnostics[0]['reason'], 'insufficient_bilateral_support')

    def test_short_acknowledgement_near_competing_turn_abstains(self):
        proposal, accepted = propose_foreground_spans(
            [span(1000, 1450)],
            [run(0, 990, 'speaker_3'), run(1510, 1700, 'speaker_1'),
             run(1710, 2800, 'speaker_3')],
            [turn(0, 3000)])
        self.assertEqual(accepted, 0)
        self.assertEqual(proposal[0]['speaker_status'], 'overlap')

    def test_competing_confirmed_speaker_inside_word_abstains(self):
        proposal, accepted = propose_foreground_spans(
            [span(400, 1200)],
            [run(800, 1000, 'speaker_3'), run(1300, 2800, 'speaker_1')],
            [turn(0, 3000)])
        self.assertEqual(accepted, 0)
        self.assertEqual(proposal[0]['speaker_status'], 'overlap')

    def test_exclusive_gap_or_ambiguous_identity_abstains(self):
        cases = [
            ([turn(0, 600)], [run(1300, 2800, 'speaker_1')]),
            ([turn(0, 3000)], [run(1300, 2000, 'speaker_1'),
                                run(2000, 2700, 'speaker_3')]),
        ]
        for exclusive, runs in cases:
            with self.subTest(exclusive=exclusive, runs=runs):
                proposal, accepted = propose_foreground_spans(
                    [span(400, 1200)], runs, exclusive)
                self.assertEqual(accepted, 0)
                self.assertEqual(proposal[0]['speaker_status'], 'overlap')

    def test_short_unknown_reply_with_only_surrounding_main_speaker_abstains(self):
        # A brief second voice can be missed by the independent identity model.
        # The surrounding main speaker alone must not claim the short word.
        proposal, accepted = propose_foreground_spans(
            [span(400, 700)],
            [run(200, 390, 'speaker_1'), run(710, 1450, 'speaker_1')],
            [turn(0, 2000)])
        self.assertEqual(accepted, 0)
        self.assertEqual(proposal[0]['speaker_status'], 'overlap')


if __name__ == '__main__':
    unittest.main()
