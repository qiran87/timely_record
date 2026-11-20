"""SenseVoice token times are reused only when acoustic ordering is valid."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_asr import SenseVoiceFinal
from live_word_attribution import align_text_bytes


class FakeRecognizer:
    def __init__(self, result):
        self.result = result

    def create_stream(self):
        return SimpleNamespace(accept_waveform=lambda *_: None, result=self.result)

    def decode_stream(self, _stream):
        pass


class LiveAsrTimestampTests(unittest.TestCase):
    def test_token_onsets_cover_same_text_without_a_second_asr_call(self):
        adapter = SenseVoiceFinal.__new__(SenseVoiceFinal)
        adapter.recognizer = FakeRecognizer(SimpleNamespace(text='甲乙，丙。',
            tokens=['甲', '乙', '，', '丙', '。'], timestamps=[.1, .2, .3, .6, .9]))
        text, tokens = adapter.decode_timed(np.zeros(16000, dtype='float32'))
        self.assertEqual(text, '甲乙，丙。')
        self.assertEqual([item['text'] for item in tokens], ['甲', '乙', '丙'])
        self.assertEqual(tokens[1]['sample_end'], round(.6 * 16000))
        self.assertEqual(len(align_text_bytes(text, tokens)), 3)

    def test_invalid_timestamp_stream_abstains(self):
        adapter = SenseVoiceFinal.__new__(SenseVoiceFinal)
        adapter.recognizer = FakeRecognizer(SimpleNamespace(text='甲乙',
            tokens=['甲', '乙'], timestamps=[.5, .3]))
        self.assertEqual(adapter.decode_timed(np.zeros(16000, dtype='float32'))[1], [])

    def test_equal_onsets_form_one_indivisible_acoustic_unit(self):
        adapter = SenseVoiceFinal.__new__(SenseVoiceFinal)
        adapter.recognizer = FakeRecognizer(SimpleNamespace(text='甲乙丙',
            tokens=['甲', '乙', '丙'], timestamps=[.1, .2, .2]))
        text, tokens = adapter.decode_timed(np.zeros(16000, dtype='float32'))
        self.assertEqual(text, '甲乙丙')
        self.assertEqual([item['text'] for item in tokens], ['甲', '乙丙'])
        self.assertGreater(tokens[-1]['sample_end'], tokens[-1]['sample_start'])
        self.assertEqual(len(align_text_bytes(text, tokens)), 2)


if __name__ == '__main__':
    unittest.main()
