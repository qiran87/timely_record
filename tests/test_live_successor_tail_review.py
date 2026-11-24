"""Synthetic checks for successor-confirmed, weak acoustic turns."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_successor_tail_review import propose_successor_tail_spans


RATE = 16000


def samples(seconds):
    return round(seconds * RATE)


def fixture(*, weak_margin=False, no_future=False):
    text = '甲方？乙方。'
    tokens = [
        {'text': '甲方', 'sample_start': samples(.4), 'sample_end': samples(4.5)},
        {'text': '乙方', 'sample_start': samples(4.6), 'sample_end': samples(8.1)},
    ]
    frames = []
    for index in range(1010):
        t = index / 100
        if .5 <= t < 1.9:
            p = (.65, .12, .04)
        elif 4.6 <= t < 8.2:
            p = (.03, .43 if weak_margin else .32, .48)
        elif 8.5 <= t < 10 and not no_future:
            p = (.02, .20, .70)
        else:
            p = (.08, .14, .15)
        frames.append((index, p))
    return text, tokens, frames


class SuccessorTailTests(unittest.TestCase):
    def propose(self, text=None, tokens=None, frames=None, **kwargs):
        original, timed, acoustic = fixture()
        return propose_successor_tail_spans(
            original if text is None else text,
            timed if tokens is None else tokens,
            acoustic if frames is None else frames,
            .01, samples(.2), samples(8.2), samples(10.1),
            kwargs.get('old_speaker', 'speaker_1'),
            kwargs.get('new_speaker', 'speaker_3'))

    def test_complete_spans_follow_one_acoustic_boundary(self):
        text, _, _ = fixture()
        spans = self.propose()
        self.assertIsNotNone(spans)
        self.assertEqual([s['speaker_ids'] for s in spans],
                         [['speaker_1'], ['speaker_3']])
        self.assertEqual([text.encode()[s['char_byte_start']:s['char_byte_end']].decode()
                          for s in spans], ['甲方？', '乙方。'])
        self.assertEqual(spans[1]['canonical_sample_start'], samples(4.6))

    def test_competing_voice_or_missing_successor_abstains(self):
        text, timed, frames = fixture(weak_margin=True)
        self.assertIsNone(self.propose(text, timed, frames))
        text, timed, frames = fixture(no_future=True)
        self.assertIsNone(self.propose(text, timed, frames))

    def test_text_boundary_and_speaker_identity_are_required(self):
        self.assertIsNone(self.propose(text='甲方，乙方。'))
        self.assertIsNone(self.propose(new_speaker='speaker_1'))
        self.assertIsNone(self.propose(new_speaker='speaker_8'))

    def test_missing_acoustic_frames_abstain(self):
        text, tokens, frames = fixture()
        self.assertIsNone(propose_successor_tail_spans(
            text, tokens, frames, .01, samples(.2), samples(8.2),
            samples(10.1), 'speaker_1', 'speaker_3',
            ((samples(6), samples(6.1)),)))


if __name__ == '__main__':
    unittest.main()
