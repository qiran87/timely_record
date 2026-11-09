"""Subprocess output is drained with fixed memory bounds on product stages."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from timely_record import DemoError, command


class CommandBoundsTests(unittest.TestCase):
    def test_excess_stdout_stops_stage(self):
        with self.assertRaises(DemoError) as raised:
            command([sys.executable, "-c", "import sys;sys.stdout.write('x'*2000000)"])
        self.assertEqual(raised.exception.code, "STAGE_OUTPUT_TOO_LARGE")

    def test_stderr_tail_and_log_omit_private_args(self):
        with tempfile.TemporaryDirectory() as base:
            log = Path(base) / "stage.log"
            result = command([sys.executable, "-c", "import sys;sys.stderr.write('secret'*10000);print('ok')"], log)
            self.assertEqual(result.stdout.strip(), "ok")
            self.assertLessEqual(len(result.stderr.encode()), 8192)
            self.assertNotIn("secret", log.read_text())
            self.assertIn("exit_code=0", log.read_text())


if __name__ == "__main__":
    unittest.main()
