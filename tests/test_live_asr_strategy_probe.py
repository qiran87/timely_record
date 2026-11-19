"""The offline comparison must actually perform the requested extra decodes."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import live_asr_strategy_probe as probe


class StrategyProbeTests(unittest.TestCase):
    def test_rolling_switch_controls_real_additional_decodes(self):
        class FakeASR:
            calls = []

            def __init__(self, *_args, **_kwargs):
                pass

            def decode_result(self, samples):
                self.calls.append(len(samples))
                return {'text': '一段', 'decode_ms': 1,
                        'audio_ms': len(samples) // 16, 'timestamps': []}

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / 'input.wav'; audio.write_bytes(b'fixture')
            spans = [(0, 8 * 16000), (8 * 16000, 16 * 16000)]
            with patch.object(probe, 'load_pcm', return_value=np.zeros(16 * 16000,
                                                                        dtype=np.float32)), \
                 patch.object(probe, 'speech_spans', return_value=spans), \
                 patch.object(probe, 'OfflineFinalASR', FakeASR):
                without = probe.replay(audio, 'sensevoice-int8', Path(directory),
                                       include_rolling=False)
                self.assertEqual(len(without['rolling_candidates']), 0)
                self.assertEqual(len(FakeASR.calls), 2)
                FakeASR.calls.clear()
                with_review = probe.replay(audio, 'sensevoice-int8', Path(directory),
                                           include_rolling=True)
                self.assertEqual(len(with_review['rolling_candidates']), 1)
                self.assertEqual(FakeASR.calls, [8 * 16000, 8 * 16000, 16 * 16000])


if __name__ == '__main__':
    unittest.main()
