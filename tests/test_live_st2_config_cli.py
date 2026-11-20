"""The source app must receive the same versioned ST2 policy it hashes."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

from src.live_algorithm import LiveST2Config


class LiveST2ConfigCliTests(unittest.TestCase):
    def test_cli_policy_matches_config_digest(self):
        root = Path(__file__).resolve().parents[1]
        value = json.loads(subprocess.check_output([sys.executable,
            str(root / 'src/timely_record.py'), '--live-config-json',
            '--live-config-strategy', 'ST2'], text=True))
        self.assertEqual(value['schema_version'], 'live.config.v8')
        self.assertEqual(value['algorithm_config_sha256'], LiveST2Config().digest())
        self.assertEqual(value['word_alignment_policy'],
                         LiveST2Config().word_alignment_policy)


if __name__ == '__main__':
    unittest.main()
