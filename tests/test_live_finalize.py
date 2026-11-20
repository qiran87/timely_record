import json
import subprocess
import tempfile
import unittest
import uuid
import sys
from hashlib import sha256
from pathlib import Path

from src.live_journal import JournalWriter, canonical

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_finalize import _visible_time_range, build_live_readable_blocks, render_live_documents

ROOT = Path(__file__).resolve().parents[1]


class LiveFinalizeTests(unittest.TestCase):
    def test_short_real_span_does_not_look_zero_length_in_transcript(self):
        self.assertEqual(_visible_time_range(144680, 144720), '144.68–144.72')
        self.assertEqual(_visible_time_range(120000, 125000), '120.0–125.0')

    def test_uncertain_internal_turn_is_not_rendered_as_a_precise_speaker(self):
        transcript = {'capture_sessions': [{'capture_index': 1, 'session_id': 's'}],
            'segments': [{'id': 'a', 'session_id': 's', 'capture_index': 1,
                'start_ms': 0, 'end_ms': 500, 'text': '先前的话后接新人的话',
                'speaker_status': 'unknown', 'speaker_ids': [],
                'flags': ['speaker_change_before_text_split']}]}
        rendered = render_live_documents(transcript, [], {})['meeting_transcript.md']
        self.assertIn('说话人切换 · 词语归属待核对', rendered)
        self.assertNotIn('speaker_1', rendered)

    def test_readable_blocks_group_continuous_speaker_without_crossing_gap_or_capture(self):
        def segment(name, capture, start, end, text, status='assigned', speaker='speaker_1'):
            return {'id': name, 'session_id': f's{capture}', 'capture_index': capture,
                'canonical_sample_start': start, 'canonical_sample_end': end,
                'start_ms': start // 16, 'end_ms': end // 16,
                'raw_asr_text': text, 'speaker_status': status,
                'speaker_ids': [speaker] if status == 'assigned' else []}
        segments = [segment('a', 1, 0, 128000, '今'),
            segment('b', 1, 128000, 160000, '天开会'),
            segment('c', 1, 160000, 192000, '嗯', 'overlap'),
            segment('d', 1, 192000, 208000, '后续'),
            segment('e', 1, 224000, 240000, '安排'),
            segment('f', 1, 240000, 256000, '另一位', speaker='speaker_2'),
            segment('g', 2, 0, 16000, '继续')]
        frozen = [{'capture_index': 1, 'entries': [{'kind': 'gap',
            'payload': {'canonical_sample_start': 208000,
                        'canonical_sample_end': 224000}}]},
            {'capture_index': 2, 'entries': []}]
        blocks = build_live_readable_blocks(segments, frozen)
        self.assertEqual([block['text'] for block in blocks],
                         ['今天开会', '嗯', '后续', '安排', '另一位', '继续'])
        self.assertEqual([len(block['source_refs']) for block in blocks], [2, 1, 1, 1, 1, 1])
        self.assertEqual([ref['segment_id'] for block in blocks
                          for ref in block['source_refs']], [item['id'] for item in segments])

    def test_archived_text_contract_uses_v4_without_claiming_core_owns_audio(self):
        with tempfile.TemporaryDirectory(prefix='timely-live-archived-') as directory:
            root = Path(directory)
            job, capture_run, session, final_run, command = (str(uuid.uuid4()) for _ in range(5))
            journal = root / 'runs' / job / capture_run / 'live_transcript.journal.v1.jsonl'
            with JournalWriter(journal) as writer:
                writer.append('started', {'session_id': session})
                last = writer.append('stopped', {'reason_code': 'USER_FINISHED',
                    'previous_seq': writer.seq, 'previous_hash': writer.hash,
                    'canonical_sample_end': 16000})
            frozen = [{'capture_index': 1, 'session_id': session, 'run_id': capture_run,
                'journal_seq': last['seq'], 'journal_hash': last['entry_hash']}]
            output = root / 'outputs' / job / final_run
            request = root / 'request.json'
            request.write_text(json.dumps({'schema_version': 'live_task.finalize.request.v2',
                'audio_policy': 'archived', 'job_id': job, 'command_id': command,
                'final_run_id': final_run, 'managed_data_root': str(root), 'summary_lang': 'zh',
                'output_dir': str(output), 'text_input_hash': sha256(canonical(frozen)).hexdigest(),
                'ordered_capture_sessions': [{'capture_index': 1, 'session_id': session,
                    'run_id': capture_run, 'close_state': 'stopped',
                    'expected_journal_seq': last['seq'], 'expected_journal_hash': last['entry_hash']}]}))
            runtime = root / 'runtime.json'
            runtime.write_text(json.dumps({'schema_version': 'runtime_manifest.v2', 'protocol_major': 1,
                'managed_data_root': str(root)}))
            command_line = [str(ROOT / '.venv-demo/bin/python'), str(ROOT / 'src/timely_record.py'),
                '--finalize-live-task', '--request-file', str(request), '--runtime-manifest', str(runtime)]
            result = subprocess.run(command_line, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['schema_version'], 'live_task.finalize.result.v2')
            run = root / 'runs' / job / final_run
            manifest = json.loads((run / 'run_manifest.json').read_text())
            transcript = json.loads((run / 'transcript.json').read_text())
            self.assertEqual(manifest['schema_version'], '4.0')
            self.assertEqual(transcript['schema_version'], '3.0')
            self.assertEqual(manifest['audio_owner'], 'timely_record_apps')
            self.assertNotIn('audio_available', manifest)
            self.assertNotIn('audio_persisted', transcript)
            (output / 'meeting_recording.wav').write_bytes(b'app-owned-audio')
            (output / 'audio_archive.v1.json').write_text('{"owner":"apps"}')
            self.assertEqual(subprocess.run(command_line, capture_output=True, text=True, timeout=30).returncode, 0)
            self.assertEqual((output / 'meeting_recording.wav').read_bytes(), b'app-owned-audio')
            self.assertEqual(set(manifest['output_hashes']), {
                'meeting_transcript.md', 'meeting_readable_transcript.md', 'meeting_minutes.md'})

    def test_no_speech_commits_three_text_files_and_idempotent_manifest(self):
        with tempfile.TemporaryDirectory(prefix='timely-live-final-') as directory:
            root = Path(directory)
            job, capture_run, session, final_run, command = (str(uuid.uuid4()) for _ in range(5))
            journal = root / 'runs' / job / capture_run / 'live_transcript.journal.v1.jsonl'
            with JournalWriter(journal) as writer:
                writer.append('started', {'session_id': session})
                last = writer.append('stopped', {'reason_code': 'USER_FINISHED',
                    'previous_seq': writer.seq, 'previous_hash': writer.hash,
                    'canonical_sample_end': 16000})
            frozen = [{'capture_index': 1, 'session_id': session, 'run_id': capture_run,
                'journal_seq': last['seq'], 'journal_hash': last['entry_hash']}]
            text_hash = sha256(canonical(frozen)).hexdigest()
            output = root / 'outputs' / job / final_run
            request = root / 'request.json'
            request.write_text(json.dumps({'schema_version': 'live_task.finalize.request.v1',
                'job_id': job, 'command_id': command, 'final_run_id': final_run,
                'managed_data_root': str(root), 'summary_lang': 'zh',
                'output_dir': str(output), 'text_input_hash': text_hash,
                'ordered_capture_sessions': [{'capture_index': 1, 'session_id': session,
                    'run_id': capture_run, 'close_state': 'stopped',
                    'expected_journal_seq': last['seq'], 'expected_journal_hash': last['entry_hash']}] }))
            runtime = root / 'runtime.json'
            runtime.write_text(json.dumps({'schema_version': 'runtime_manifest.v2',
                'protocol_major': 1, 'managed_data_root': str(root)}))
            command_line = [str(ROOT / '.venv-demo/bin/python'), str(ROOT / 'src/timely_record.py'),
                '--finalize-live-task', '--request-file', str(request), '--runtime-manifest', str(runtime)]
            partial = root / 'runs' / job / final_run
            partial.mkdir(parents=True)
            (partial / 'incomplete.txt').write_text('unpublished')
            output.mkdir(parents=True)
            (output / 'incomplete.txt').write_text('unpublished')
            first = subprocess.run(command_line, capture_output=True, text=True, timeout=30)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertFalse((partial / 'incomplete.txt').exists())
            result = json.loads(first.stdout)
            self.assertEqual(result['outcome'], 'committed')
            self.assertEqual(len(list(output.iterdir())), 3)
            manifest = json.loads((root / 'runs' / job / final_run / 'run_manifest.json').read_text())
            self.assertEqual(manifest['status'], 'completed_no_speech')
            self.assertEqual(manifest['audio_available'], False)
            second = subprocess.run(command_line, capture_output=True, text=True, timeout=30)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(json.loads(second.stdout)['output_manifest_sha256'], result['output_manifest_sha256'])
            other = root / 'other'; other.mkdir()
            runtime.write_text(json.dumps({'schema_version': 'runtime_manifest.v2',
                'protocol_major': 1, 'managed_data_root': str(other)}))
            rejected = subprocess.run(command_line, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn('LIVE_PATH_INVALID', rejected.stderr)

    def test_asr_empty_gap_cannot_be_reported_as_no_speech_success(self):
        with tempfile.TemporaryDirectory(prefix='timely-live-empty-asr-') as directory:
            root = Path(directory)
            job, capture_run, session, final_run, command = (str(uuid.uuid4()) for _ in range(5))
            journal = root / 'runs' / job / capture_run / 'live_transcript.journal.v1.jsonl'
            with JournalWriter(journal) as writer:
                writer.append('started', {'session_id': session})
                writer.append('gap', {'reason_code': 'ASR_EMPTY',
                    'canonical_sample_start': 0, 'canonical_sample_end': 16000})
                last = writer.append('stopped', {'reason_code': 'USER_FINISHED',
                    'previous_seq': writer.seq, 'previous_hash': writer.hash,
                    'canonical_sample_end': 16000})
            frozen = [{'capture_index': 1, 'session_id': session, 'run_id': capture_run,
                'journal_seq': last['seq'], 'journal_hash': last['entry_hash']}]
            output = root / 'outputs' / job / final_run
            request = root / 'request.json'
            request.write_text(json.dumps({'schema_version': 'live_task.finalize.request.v1',
                'job_id': job, 'command_id': command, 'final_run_id': final_run,
                'managed_data_root': str(root), 'summary_lang': 'zh',
                'output_dir': str(output), 'text_input_hash': sha256(canonical(frozen)).hexdigest(),
                'ordered_capture_sessions': [{'capture_index': 1, 'session_id': session,
                    'run_id': capture_run, 'close_state': 'stopped',
                    'expected_journal_seq': last['seq'], 'expected_journal_hash': last['entry_hash']}] }))
            runtime = root / 'runtime.json'
            runtime.write_text(json.dumps({'schema_version': 'runtime_manifest.v2', 'protocol_major': 1,
                'managed_data_root': str(root)}))
            result = subprocess.run([str(ROOT / '.venv-demo/bin/python'),
                str(ROOT / 'src/timely_record.py'), '--finalize-live-task', '--request-file', str(request),
                '--runtime-manifest', str(runtime)], capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
