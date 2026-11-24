import sys
from pathlib import Path
from hashlib import sha256
import unittest
import json
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_finalize import (LiveFinalizeError, replay_span_revisions,
                           build_live_readable_blocks_v3, render_live_documents,
                           execute)
from live_readable_turns import build_readable_turns_v1
from unittest.mock import patch
from live_journal import JournalWriter, canonical


def source(text='甲乙'):
    return {'id': 'segment_1', 'session_id': 'session_1', 'capture_index': 1,
            'canonical_sample_start': 0, 'canonical_sample_end': 16000,
            'start_ms': 0, 'end_ms': 1000, 'raw_asr_text': text, 'text': text,
            'text_revision': 0, 'speaker_revision': 0, 'speaker_status': 'unknown',
            'speaker_ids': [], 'flags': []}


def span_event():
    return {'kind': 'speaker_span_revision', 'payload': {
        'schema_version': 'live.speaker_span_revision.v1', 'policy_id': 'test',
        'edits': [{'segment_id': 'segment_1', 'previous_revision': 0, 'revision': 1,
                   'base_text_revision': 0, 'base_text_sha256': sha256('甲乙'.encode()).hexdigest(),
                   'spans': [{'char_byte_start': 0, 'char_byte_end': 3,
                              'canonical_sample_start': 0, 'canonical_sample_end': 8000,
                              'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                              'time_evidence': 'aligned_acoustic'},
                             {'char_byte_start': 3, 'char_byte_end': 6,
                              'canonical_sample_start': 8000, 'canonical_sample_end': 16000,
                              'speaker_status': 'assigned', 'speaker_ids': ['speaker_2'],
                              'time_evidence': 'aligned_acoustic'}]}]}}


class SpanFinalizeTests(unittest.TestCase):
    def capture(self, entries):
        return [{'session_id': 'session_1', 'capture_index': 1,
                 'journal_version': 3, 'entries': entries}]

    def test_span_projection_preserves_original_source_once(self):
        segments = [source()]
        frozen = self.capture([span_event()])
        replay_span_revisions(segments, frozen)
        blocks = build_live_readable_blocks_v3(segments, frozen)
        self.assertEqual([b['text'] for b in blocks], ['甲', '乙'])
        self.assertEqual([b['source_refs'][0]['span_index'] for b in blocks], [0, 1])
        docs = render_live_documents({'schema_version': '2.1', 'segments': segments,
            'capture_sessions': [{'capture_index': 1}]}, blocks, {})
        self.assertEqual(docs['meeting_transcript.md'].count('甲'), 1)
        self.assertEqual(docs['meeting_transcript.md'].count('乙'), 1)

    def test_default_reader_projection_never_calls_semantic_model(self):
        segments = [source()]
        frozen = self.capture([span_event()])
        replay_span_revisions(segments, frozen)
        blocks = build_live_readable_blocks_v3(segments, frozen)
        with patch('live_readable_l37.choose_relations',
                   side_effect=AssertionError('model must stay off')):
            projection = build_readable_turns_v1(
                {'schema_version': '2.1', 'segments': segments}, blocks)
        self.assertEqual(''.join(row['text'] for row in projection['turns']), '甲乙')

    def test_later_text_revision_invalidates_old_spans(self):
        segments = [source('甲乙丙')]
        segments[0]['text'] = '甲乙丙'
        segments[0]['text_revision'] = 1
        initial = span_event()
        initial['payload']['edits'][0]['base_text_sha256'] = sha256('甲乙'.encode()).hexdigest()
        edit = {'kind': 'text_revision', 'payload': {'edits': [{
            'segment_id': 'segment_1', 'previous_revision': 0, 'revision': 1,
            'before_sha256': sha256('甲乙'.encode()).hexdigest(), 'text': '甲乙丙'}]}}
        segments[0]['raw_asr_text'] = '甲乙'
        replay_span_revisions(segments, self.capture([initial, edit]))
        self.assertEqual(segments[0]['speaker_spans'][0]['speaker_status'], 'unknown')
        self.assertEqual(segments[0]['speaker_spans'][0]['char_byte_end'], len('甲乙丙'.encode()))

    def test_whole_speaker_revision_cannot_override_invalidated_span(self):
        segments = [source('甲乙丙')]
        segments[0]['raw_asr_text'] = '甲乙'
        segments[0]['text_revision'] = 1
        later_text = {'kind': 'text_revision', 'payload': {'edits': [{
            'segment_id': 'segment_1', 'previous_revision': 0, 'revision': 1,
            'before_sha256': sha256('甲乙'.encode()).hexdigest(), 'text': '甲乙丙'}]}}
        whole = {'kind': 'speaker_revision', 'payload': {
            'segment_id': 'segment_1', 'previous_revision': 0, 'revision': 1,
            'speaker_status': 'assigned', 'speaker_ids': ['speaker_2']}}
        with self.assertRaisesRegex(LiveFinalizeError, 'JOURNAL_CORRUPT'):
            replay_span_revisions(segments, self.capture([span_event(), later_text, whole]))

    def test_invalid_second_edit_cannot_partially_apply(self):
        segments = [source(), {**source(), 'id': 'segment_2'}]
        event = span_event()
        second = {**event['payload']['edits'][0], 'segment_id': 'segment_2',
                  'base_text_sha256': '0'*64}
        event['payload']['edits'].append(second)
        with self.assertRaisesRegex(LiveFinalizeError, 'JOURNAL_CORRUPT'):
            replay_span_revisions(segments, self.capture([event]))
        self.assertNotIn('speaker_spans', segments[0])

    def test_v3_finalize_writes_three_documents_and_versioned_artifacts(self):
        class StubCore:
            @staticmethod
            def read(path):
                return json.loads(Path(path).read_text())

            @staticmethod
            def summary_stage(work, *_):
                (work / 'minutes.json').write_text(json.dumps({key: [] for key in
                    ('abstract', 'topics', 'decisions', 'action_items', 'risks', 'open_questions')}))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            job, run, sid, final, command = (str(uuid.uuid4()) for _ in range(5))
            journal = root / 'runs' / job / run / 'live_transcript.journal.v3.jsonl'
            with JournalWriter(journal) as writer:
                writer.append('started', {'session_id': sid, 'capture_index': 1})
                writer.append('final', {'segments': [{
                    'segment_id': 'segment_1', 'raw_asr_text': '甲乙',
                    'canonical_sample_start': 0, 'canonical_sample_end': 16000,
                    'start_ms': 0, 'end_ms': 1000, 'speaker_status': 'unknown',
                    'speaker_ids': [], 'speaker_revision': 0, 'flags': []}]})
                writer.append('speaker_span_revision', span_event()['payload'])
                last = writer.append('stopped', {'reason_code': 'USER_FINISHED',
                    'previous_seq': writer.seq, 'previous_hash': writer.hash,
                    'canonical_sample_end': 16000})
            frozen_key = [{'capture_index': 1, 'session_id': sid, 'run_id': run,
                           'journal_seq': last['seq'], 'journal_hash': last['entry_hash']}]
            output = root / 'outputs' / job / final
            request = root / 'request.json'
            request.write_text(json.dumps({'schema_version': 'live_task.finalize.request.v1',
                'job_id': job, 'command_id': command, 'final_run_id': final,
                'managed_data_root': str(root), 'summary_lang': 'zh', 'output_dir': str(output),
                'text_input_hash': sha256(canonical(frozen_key)).hexdigest(),
                'ordered_capture_sessions': [{'capture_index': 1, 'session_id': sid,
                  'run_id': run, 'journal_version': 3, 'close_state': 'stopped',
                  'expected_journal_seq': last['seq'], 'expected_journal_hash': last['entry_hash']}]}))
            model = root / 'models/summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
            model.parent.mkdir(parents=True)
            model.write_bytes(b'fixture')
            llama = root / 'llama'
            llama.write_bytes(b'fixture')
            execute(StubCore(), str(request), {'model_root': str(root / 'models'),
                'llama_path': str(llama), 'schema_version': 'runtime_manifest.v2',
                'managed_data_root': str(root)})
            result = root / 'runs' / job / final
            manifest = json.loads((result / 'run_manifest.json').read_text())
            transcript = json.loads((result / 'transcript.json').read_text())
            readable = json.loads((result / 'readable_blocks.v3.json').read_text())
            turns = json.loads((result / 'readable_turns.v1.json').read_text())
            summary_input = json.loads((result / 'summary_input.json').read_text())
            self.assertEqual((manifest['schema_version'], transcript['schema_version'],
                              readable['schema_version']), ('3.2', '2.1', 'readable_blocks.v3'))
            self.assertEqual(turns['schema_version'], 'readable_turns.v1')
            self.assertEqual([item['speaker_id'] for item in turns['turns']], ['speaker_1', 'speaker_2'])
            self.assertIn('readable_turns.v1.json', manifest['artifact_hashes'])
            self.assertIn('[00:00.000–00:00.500] speaker_1：甲',
                          (output / 'meeting_readable_transcript.md').read_text())
            self.assertEqual(len(transcript['segments']), 1)
            self.assertEqual([block['text'] for block in readable['blocks']], ['甲', '乙'])
            self.assertEqual(summary_input['segments'][0]['speaker_status'], 'unknown')
            self.assertIn('speaker_mixed_span', summary_input['segments'][0]['flags'])
            self.assertEqual((output / 'meeting_transcript.md').read_text().count('speaker_'), 2)
            self.assertTrue(all((output / name).is_file() for name in
                ('meeting_transcript.md', 'meeting_readable_transcript.md', 'meeting_minutes.md')))


if __name__ == '__main__':
    unittest.main()
