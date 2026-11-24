"""The source app must receive the same versioned ST2 policy it hashes."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

from src.live_algorithm import LiveB2Config, LiveST1Config, LiveST2Config, LiveST2ForegroundConfig, LiveST2OverlapConfig, LiveST2SuccessorConfig


class LiveST2ConfigCliTests(unittest.TestCase):
    def test_st1_is_available_and_inherited_by_default_st2(self):
        root = Path(__file__).resolve().parents[1]
        value = json.loads(subprocess.check_output([sys.executable,
            str(root / 'src/timely_record.py'), '--live-config-json',
            '--live-config-strategy', 'ST1'], text=True))
        self.assertEqual(value['schema_version'], 'live.config.v7')
        self.assertEqual(value['asr_strategy_id'], 'ST1')
        self.assertEqual(value['algorithm_config_sha256'], LiveST1Config().digest())
        self.assertEqual(value['speaker_turn_policy'], LiveST1Config().speaker_turn_policy)
        self.assertTrue(issubclass(LiveST2ForegroundConfig, LiveST1Config))

    def test_default_is_st2_foreground_and_explicit_b2_remains_available(self):
        root = Path(__file__).resolve().parents[1]
        base = [sys.executable, str(root / 'src/timely_record.py'), '--live-config-json']
        default = json.loads(subprocess.check_output(base, text=True))
        self.assertEqual(default['schema_version'], 'live.config.v8')
        self.assertEqual(default['algorithm_config_sha256'], LiveST2SuccessorConfig().digest())
        self.assertEqual(default['foreground_review_policy'], 'pyannote_word_owner_v2')
        self.assertEqual(default['overlap_turn_refinement_policy'],
                         LiveST2SuccessorConfig().overlap_turn_refinement_policy)
        self.assertEqual(default['successor_tail_review_policy'],
                         LiveST2SuccessorConfig().successor_tail_review_policy)
        old = json.loads(subprocess.check_output(base + ['--live-config-strategy', 'B2'], text=True))
        self.assertEqual(old['schema_version'], 'live.config.v2')
        self.assertEqual(old['algorithm_config_sha256'], LiveB2Config().digest())

    def test_cli_policy_matches_config_digest(self):
        root = Path(__file__).resolve().parents[1]
        value = json.loads(subprocess.check_output([sys.executable,
            str(root / 'src/timely_record.py'), '--live-config-json',
            '--live-config-strategy', 'ST2'], text=True))
        self.assertEqual(value['schema_version'], 'live.config.v8')
        self.assertEqual(value['algorithm_config_sha256'], LiveST2Config().digest())
        self.assertEqual(value['word_alignment_policy'],
                         LiveST2Config().word_alignment_policy)

    def test_foreground_variant_is_the_new_internal_st2_baseline(self):
        root = Path(__file__).resolve().parents[1]
        value = json.loads(subprocess.check_output([sys.executable,
            str(root / 'src/timely_record.py'), '--live-config-json',
            '--live-config-strategy', 'ST2', '--live-config-foreground-review'],
            text=True))
        self.assertEqual(value['schema_version'], 'live.config.v8')
        self.assertEqual(value['asr_strategy_id'], 'ST2')
        self.assertEqual(value['algorithm_config_sha256'],
                         LiveST2SuccessorConfig().digest())
        self.assertEqual(value['foreground_review_policy'], 'pyannote_word_owner_v2')
        self.assertFalse(hasattr(LiveST2ForegroundConfig(), 'foreground_solo_priority_ratio'))

    def test_overlap_experiment_has_distinct_hash_and_requires_foreground(self):
        root = Path(__file__).resolve().parents[1]
        base = [sys.executable, str(root / 'src/timely_record.py'), '--live-config-json',
                '--live-config-strategy', 'ST2']
        value = json.loads(subprocess.check_output(base + [
            '--live-config-foreground-review', '--live-config-overlap-turn-refinement'],
            text=True))
        self.assertEqual(value['algorithm_config_sha256'], LiveST2OverlapConfig().digest())
        self.assertNotEqual(value['algorithm_config_sha256'], LiveST2ForegroundConfig().digest())
        self.assertEqual(value['overlap_turn_refinement_policy'],
                         LiveST2OverlapConfig().overlap_turn_refinement_policy)
        denied = subprocess.run(base + ['--live-config-overlap-turn-refinement'],
                                capture_output=True, text=True)
        self.assertNotEqual(denied.returncode, 0)

    def test_successor_review_is_distinct_and_requires_prior_experiment(self):
        root = Path(__file__).resolve().parents[1]
        base = [sys.executable, str(root / 'src/timely_record.py'), '--live-config-json',
                '--live-config-strategy', 'ST2']
        flags = ['--live-config-foreground-review',
                 '--live-config-overlap-turn-refinement',
                 '--live-config-successor-tail-review']
        value = json.loads(subprocess.check_output(base + flags, text=True))
        self.assertEqual(value['algorithm_config_sha256'], LiveST2SuccessorConfig().digest())
        self.assertNotEqual(value['algorithm_config_sha256'], LiveST2OverlapConfig().digest())
        self.assertEqual(value['successor_tail_review_policy'],
                         LiveST2SuccessorConfig().successor_tail_review_policy)
        denied = subprocess.run(base + [flags[0], flags[-1]],
                                capture_output=True, text=True)
        self.assertNotEqual(denied.returncode, 0)


if __name__ == '__main__':
    unittest.main()
