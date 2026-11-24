"""A reviewed archived run keeps the current reader-turn contract."""

import json
import sys
import tempfile
import unittest
import uuid
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_finalize import build_live_readable_blocks_v3
from live_review_publish import publish


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    return sha256(path.read_bytes()).hexdigest()


class ReviewedReaderTurnTests(unittest.TestCase):
    def test_archived_v42_review_regenerates_turns_and_invalidates_edited_spans(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            job, parent, new, session = (str(uuid.uuid4()) for _ in range(4))
            run = root / 'runs' / job / parent
            output = root / 'outputs' / job / parent
            run.mkdir(parents=True); output.mkdir(parents=True)
            segments = []
            for index, text in enumerate(('甲。', '乙', '完')):
                start, end = index * 8000, (index + 1) * 8000
                segments.append({'id': f'segment_{index + 1}', 'session_id': session,
                    'capture_index': 1, 'start_ms': start // 16, 'end_ms': end // 16,
                    'canonical_sample_start': start, 'canonical_sample_end': end,
                    'raw_asr_text': text, 'text': text, 'language': 'mixed',
                    'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'], 'flags': [],
                    'speaker_spans': [{'char_byte_start': 0,
                        'char_byte_end': len(text.encode('utf-8')),
                        'canonical_sample_start': start, 'canonical_sample_end': end,
                        'speaker_status': 'assigned', 'speaker_ids': ['speaker_1'],
                        'time_evidence': 'aligned_acoustic'}]})
            transcript = {'schema_version': '3.1', 'text_input_hash': 'a' * 64,
                'capture_sessions': [{'capture_index': 1, 'session_id': session}],
                'segments': segments, 'audio_policy': 'archived',
                'audio_owner': 'timely_record_apps'}
            artifact_hashes = {
                'transcript.json': write_json(run / 'transcript.json', transcript),
                'readable_blocks.v3.json': write_json(run / 'readable_blocks.v3.json',
                    {'schema_version': 'readable_blocks.v3',
                     'blocks': build_live_readable_blocks_v3(segments, [])}),
                'summary_input.json': write_json(run / 'summary_input.json',
                    {'duration_ms': 1500})}
            wav = output / 'meeting_recording.wav'
            wav.write_bytes(b'synthetic fixture')
            wav_hash = sha256(wav.read_bytes()).hexdigest()
            archive_hash = write_json(output / 'audio_archive.v1.json', {
                'schema_version': 'audio_archive.v1', 'job_id': job, 'complete': True,
                'wav_relpath': f'outputs/{job}/{parent}/meeting_recording.wav',
                'wav_sha256': wav_hash, 'wav_size_bytes': wav.stat().st_size})
            manifest = {'schema_version': '4.2', 'job_id': job, 'run_id': parent,
                'status': 'completed', 'audio_policy': 'archived',
                'output_dir': str(output), 'artifact_hashes': artifact_hashes,
                'text_input_hash': transcript['text_input_hash']}
            parent_manifest_hash = write_json(run / 'run_manifest.json', manifest)
            review = root / 'review.json'
            review_hash = write_json(review, {'archive_manifest_sha256': archive_hash})
            approval = root / 'approval.json'
            write_json(approval, {'review_sha256': review_hash, 'job_id': job,
                                  'parent_manifest_sha256': parent_manifest_hash})
            model = root / 'models/summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
            model.parent.mkdir(parents=True); model.write_bytes(b'fixture')
            llama = root / 'llama'; llama.write_bytes(b'fixture')
            revised = json.loads(json.dumps(segments))
            revised[0]['text'] = '甲'; revised[1]['text'] = '丙'
            ledger = [{'left_ref': [session, 'segment_1'],
                       'right_ref': [session, 'segment_2']}]
            def summary(work, *_):
                write_json(work / 'minutes.json', {key: [] for key in
                    ('abstract', 'topics', 'decisions', 'action_items', 'risks', 'open_questions')})
            with patch('live_review_publish.apply_approved_boundary_edits',
                       return_value=(revised, ledger)), patch(
                       'live_review_publish.core.summary_stage', side_effect=summary):
                publish(root, job, parent, new, review, approval,
                        model_root=root / 'models', llama_path=llama)
            result = root / 'runs' / job / new
            result_manifest = json.loads((result / 'run_manifest.json').read_text())
            result_transcript = json.loads((result / 'transcript.json').read_text())
            reader = json.loads((result / 'readable_turns.v1.json').read_text())
            self.assertEqual(result_manifest['schema_version'], '4.2')
            self.assertEqual(result_manifest['status'], 'completed_with_warnings')
            self.assertEqual(result_manifest['readable_projection'], 'readable_turns.v1')
            self.assertEqual([item['speaker_spans'][0]['speaker_status']
                              for item in result_transcript['segments']],
                             ['unknown', 'unknown', 'assigned'])
            self.assertEqual(''.join(item['text'] for item in reader['turns']), '甲丙完')
            self.assertEqual(reader['pending_review_parts'], 2)
            self.assertIn('speaker_1：甲丙完',
                (root / 'outputs' / job / new / 'meeting_readable_transcript.md').read_text())


if __name__ == '__main__':
    unittest.main()
