import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from timely_record import DemoError, preflight  # noqa: E402


class DesktopGateTests(unittest.TestCase):
    def test_original_desktop_config_explains_measured_cpu_limit(self):
        config = {"pipeline": "desktop", "status": "cpu_feasibility_blocked"}
        with self.assertRaises(DemoError) as context:
            preflight(config, "host")
        self.assertEqual(context.exception.code, "MODEL_TOO_SLOW")
        self.assertIn("11.5 seconds", str(context.exception))


if __name__ == "__main__":
    unittest.main()
