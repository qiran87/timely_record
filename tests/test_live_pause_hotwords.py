import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_hotwords import ExactHotwords, HotwordConfigError
from live_journal import JournalWriter, read_prefix
from live_session import LiveSession


class ExactHotwordTests(unittest.TestCase):
    def test_explicit_replacements_are_non_cascading_and_longest_first(self):
        matcher = ExactHotwords([
            {'wrong': '北见工', 'right': '北建工'},
            {'wrong': '见工', 'right': '建工'},
            {'wrong': 'AI助守', 'right': 'AI助手'},
        ])
        revised, matches = matcher.apply('北见工与AI助守沟通，北建工已知情。')
        self.assertEqual(revised, '北建工与AI助手沟通，北建工已知情。')
        self.assertEqual([item['wrong'] for item in matches], ['北见工', 'AI助守'])

    def test_latin_fragment_is_not_replaced_inside_larger_word(self):
        matcher = ExactHotwords([{'wrong': 'Win10', 'right': 'Win11'}])
        self.assertEqual(matcher.apply('Win100 和 Win10')[0], 'Win100 和 Win11')

    def test_ambiguous_and_unbounded_rules_rejected(self):
        for rules in ([{'wrong': '北建', 'right': '北建工'}],
                      [{'wrong': '甲', 'right': '乙'}],
                      [{'wrong': '甲方', 'right': '乙方'}] * 33):
            with self.subTest(rules=rules[:1]), self.assertRaises(HotwordConfigError):
                ExactHotwords(rules)

    def test_revision_keeps_raw_asr_and_replays_from_journal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'live_transcript.journal.v2.jsonl'
            segment = {'segment_id': 'event_00001:1', 'raw_asr_text': '联系北见工。',
                       'text': '联系北见工。', 'text_revision': 0}
            with JournalWriter(path) as writer:
                session = LiveSession.__new__(LiveSession)
                session.hotwords = ExactHotwords([{'wrong': '北见工', 'right': '北建工'}])
                session.journal = writer
                session.recent_segments = {segment['segment_id']: segment}
                session.review_metrics = {'text_revisions': 0}
                session._emit = lambda *args, **kwargs: None
                session._commit_hotwords([segment])
            self.assertEqual(segment['raw_asr_text'], '联系北见工。')
            self.assertEqual(segment['text'], '联系北建工。')
            entries = read_prefix(path)['entries']
            self.assertEqual(entries[0]['kind'], 'text_revision')
            self.assertEqual(entries[0]['payload']['edits'][0]['before_sha256'],
                             __import__('hashlib').sha256('联系北见工。'.encode()).hexdigest())

    def test_later_review_cannot_undo_explicit_rule(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'live_transcript.journal.v2.jsonl'
            segment = {'segment_id': 'event_00001:1', 'raw_asr_text': '联系北见工。',
                       'text': '联系北建工。', 'text_revision': 1}
            with JournalWriter(path) as writer:
                session = LiveSession.__new__(LiveSession)
                session.hotwords = ExactHotwords([{'wrong': '北见工', 'right': '北建工'}])
                session.journal = writer
                session.recent_segments = {segment['segment_id']: segment}
                session.review_metrics = {'text_revisions': 0}
                session._emit = lambda *args, **kwargs: None
                edit = {'segment_id': segment['segment_id'], 'previous_revision': 1,
                        'revision': 2, 'before_sha256': __import__('hashlib').sha256(
                            segment['text'].encode()).hexdigest(), 'text': '联系北见工。'}
                with patch('live_session.chosen_edits', return_value=[edit]):
                    self.assertFalse(session._commit_review({}, 'candidate'))
            self.assertEqual(segment['text'], '联系北建工。')
            self.assertEqual(read_prefix(path)['entries'], [])


if __name__ == '__main__':
    unittest.main()
