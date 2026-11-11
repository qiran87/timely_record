import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import desktop_inference  # noqa: E402
import timely_record  # noqa: E402


class InferenceThreadTests(unittest.TestCase):
    def test_product_and_desktop_worker_respect_two_cpu_guest(self):
        with patch("os.cpu_count", return_value=2), patch.dict(os.environ, {"OMP_NUM_THREADS": "4"}):
            self.assertEqual(timely_record.inference_threads(), 2)
            self.assertEqual(desktop_inference.inference_threads(), 2)

    def test_desktop_worker_respects_smaller_explicit_budget(self):
        with patch("os.cpu_count", return_value=8), patch.dict(os.environ, {"OMP_NUM_THREADS": "1"}):
            self.assertEqual(desktop_inference.inference_threads(), 1)


if __name__ == "__main__":
    unittest.main()
