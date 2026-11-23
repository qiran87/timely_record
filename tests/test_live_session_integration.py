"""Real local-model smoke: no microphone, no audio file is written by core."""
import json
import struct
import subprocess
import tempfile
import unittest
import uuid
import wave
from pathlib import Path

import numpy as np

from src.live_algorithm import AlgorithmConfig, LiveB4Config, LiveST1Config, WholeSpanConfig
from src.live_journal import read_prefix

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
BASE = WORKSPACE / "timely_record_apps/.local-dev-data/models/pc-offline/internal-test-v1"
PREVIEW = ROOT / "model_store/desktop/asr-paraformer-streaming-bilingual-zh-en/c9d662eca7ca87765078148501659faa24e842ed"
SPEAKER = ROOT / "deps_store/build/nemo-speech-release/extracted/nemo-speech-0.3.0-macos-x86_64-cpu/bin/nemo-speech"
QWEN06 = ROOT / "model_store/candidates/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25"


def frame(kind, payload):
    return struct.pack('<4sBBHI', b'TRL1', 1, kind, 0, len(payload)) + payload


@unittest.skipUnless(BASE.is_dir() and PREVIEW.is_dir() and SPEAKER.is_file(), "local models unavailable")
class LiveSessionIntegrationTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'runs/probes/chinese_12s.wav').is_file(),
                         'local speech fixture unavailable')
    def test_b4_context_windows_preserve_v2_journal_and_audio_bound(self):
        audio_path = ROOT / 'runs/probes/chinese_12s.wav'
        with tempfile.TemporaryDirectory(prefix='timely-live-b4-') as directory:
            data = Path(directory)
            job, run, session = (str(uuid.uuid4()) for _ in range(3))
            runtime = data / 'runtime.json'
            runtime.write_text(json.dumps({'schema_version': 'runtime_manifest.v2',
                'protocol_major': 1, 'managed_data_root': str(data), 'model_root': str(BASE),
                'speaker_runner_command': [str(SPEAKER)],
                'llama_path': str(ROOT / 'deps_store/build/llama/bin/llama-completion')}))
            request = data / 'request.json'
            request.write_text(json.dumps({'schema_version': 'live.session.request.v4',
                'job_id': job, 'run_id': run, 'session_id': session,
                'capture_index': 1, 'managed_data_root': str(data),
                'remaining_capture_ms': 20000, 'asr_strategy_id': 'B4',
                'algorithm_config_sha256': LiveB4Config().digest(),
                'preview_model_root': str(PREVIEW), 'context_right_seconds': 3}))
            with wave.open(str(audio_path)) as source:
                pcm = np.frombuffer(source.readframes(source.getnframes()),
                                    dtype='<i2').astype('<f4') / 32768
            packets = []
            for seq, start in enumerate(range(0, len(pcm), 1600)):
                chunk = pcm[start:start + 1600]
                payload = struct.pack('<16sQQIBBI', uuid.UUID(session).bytes,
                    seq, start, 16000, 1, 1, len(chunk)) + chunk.astype('<f4').tobytes()
                packets.append(frame(2, payload))
            process = subprocess.run([str(ROOT / '.venv-demo/bin/python'),
                str(ROOT / 'src/timely_record.py'), '--live-session', '--request-file', str(request),
                '--runtime-manifest', str(runtime)],
                input=frame(1, json.dumps({'session_id': session}).encode()) + b''.join(packets) +
                      frame(3, json.dumps({'session_id': session,
                                           'reason_code': 'USER_FINISHED'}).encode()),
                capture_output=True, timeout=180)
            self.assertEqual(process.returncode, 0, process.stderr.decode(errors='replace'))
            events = [json.loads(line) for line in process.stdout.splitlines()]
            self.assertEqual(events[0]['asr_strategy_id'], 'B4')
            self.assertEqual(events[-1]['kind'], 'stopped')
            journal = data / 'runs' / job / run / 'live_transcript.journal.v2.jsonl'
            saved = read_prefix(journal)
            self.assertFalse(saved['damaged'])
            self.assertEqual(saved['entries'][0]['payload']['context_right_seconds'], 3)
            self.assertGreaterEqual(saved['entries'][-1]['payload']['nearline_metrics']['context_windows'], 1)

    @unittest.skipUnless((ROOT / 'runs/probes/chinese_12s.wav').is_file(),
                         'local speech fixture unavailable')
    def test_st1_real_speech_writes_acoustic_turn_timeline(self):
        with tempfile.TemporaryDirectory(prefix='timely-live-st1-') as directory:
            data = Path(directory)
            job, run, session = (str(uuid.uuid4()) for _ in range(3))
            runtime = data / 'runtime.json'
            runtime.write_text(json.dumps({'schema_version': 'runtime_manifest.v2',
                'protocol_major': 1, 'managed_data_root': str(data), 'model_root': str(BASE),
                'speaker_runner_command': [str(SPEAKER)],
                'llama_path': str(ROOT / 'deps_store/build/llama/bin/llama-completion')}))
            request = data / 'request.json'
            request.write_text(json.dumps({'schema_version': 'live.session.request.v7',
                'job_id': job, 'run_id': run, 'session_id': session,
                'capture_index': 1, 'managed_data_root': str(data),
                'remaining_capture_ms': 20000, 'asr_strategy_id': 'ST1',
                'algorithm_config_sha256': LiveST1Config().digest(),
                'preview_model_root': str(PREVIEW), 'context_right_seconds': 2,
                'right_context_frames': 1}))
            with wave.open(str(ROOT / 'runs/probes/chinese_12s.wav')) as source:
                pcm = np.frombuffer(source.readframes(source.getnframes()),
                                    dtype='<i2').astype('<f4') / 32768
            packets = []
            for seq, start in enumerate(range(0, len(pcm), 1600)):
                chunk = pcm[start:start + 1600]
                payload = struct.pack('<16sQQIBBI', uuid.UUID(session).bytes,
                    seq, start, 16000, 1, 1, len(chunk)) + chunk.astype('<f4').tobytes()
                packets.append(frame(2, payload))
            result = subprocess.run([str(ROOT / '.venv-demo/bin/python'),
                str(ROOT / 'src/timely_record.py'), '--live-session', '--request-file', str(request),
                '--runtime-manifest', str(runtime)],
                input=frame(1, json.dumps({'session_id': session}).encode()) + b''.join(packets) +
                      frame(3, json.dumps({'session_id': session,
                                           'reason_code': 'USER_FINISHED'}).encode()),
                capture_output=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            events = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(events[0]['asr_strategy_id'], 'ST1')
            self.assertTrue(any(item['kind'] == 'final' for item in events))
            self.assertEqual(events[-1]['kind'], 'stopped')
            run_dir = data / 'runs' / job / run
            journal = read_prefix(run_dir / 'live_transcript.journal.v2.jsonl')
            self.assertFalse(journal['damaged'])
            self.assertEqual(journal['entries'][0]['payload']['asr_strategy_id'], 'ST1')
            shadow = [json.loads(line) for line in
                      (run_dir / 'speaker_turn_shadow.v1.jsonl').read_text().splitlines()]
            self.assertTrue(any(item['kind'] == 'run' for item in shadow))
            self.assertEqual(shadow[-1]['kind'], 'summary')

    @unittest.skipUnless(QWEN06.is_dir() and (ROOT / 'runs/probes/chinese_12s.wav').is_file(),
                         'local candidate and speech fixture unavailable')
    def test_b3_candidate_preserves_v2_journal_contract_and_has_real_final_text(self):
        audio_path = ROOT / 'runs/probes/chinese_12s.wav'
        with tempfile.TemporaryDirectory(prefix='timely-live-b3-') as directory:
            data = Path(directory)
            job, run, session = (str(uuid.uuid4()) for _ in range(3))
            runtime = data / 'runtime.json'
            runtime.write_text(json.dumps({'schema_version': 'runtime_manifest.v2',
                'protocol_major': 1, 'managed_data_root': str(data), 'model_root': str(BASE),
                'speaker_runner_command': [str(SPEAKER)],
                'llama_path': str(ROOT / 'deps_store/build/llama/bin/llama-completion')}))
            request = data / 'request.json'
            request.write_text(json.dumps({'schema_version': 'live.session.request.v3',
                'job_id': job, 'run_id': run, 'session_id': session,
                'capture_index': 1, 'managed_data_root': str(data),
                'remaining_capture_ms': 20000, 'asr_strategy_id': 'B3',
                'algorithm_config_sha256': WholeSpanConfig().digest(),
                'preview_model_root': str(PREVIEW),
                'final_asr': {'model_id': 'qwen3-asr-0.6b-int8',
                              'model_dir': str(QWEN06)},
                'nearline_review': True}))
            with wave.open(str(audio_path)) as source:
                self.assertEqual((source.getnchannels(), source.getframerate(), source.getsampwidth()),
                                 (1, 16000, 2))
                pcm = np.frombuffer(source.readframes(source.getnframes()),
                                    dtype='<i2').astype('<f4') / 32768
            packets = []
            for seq, start in enumerate(range(0, len(pcm), 1600)):
                chunk = pcm[start:start + 1600]
                payload = struct.pack('<16sQQIBBI', uuid.UUID(session).bytes,
                    seq, start, 16000, 1, 1, len(chunk)) + chunk.astype('<f4').tobytes()
                packets.append(frame(2, payload))
            process = subprocess.run([str(ROOT / '.venv-demo/bin/python'),
                str(ROOT / 'src/timely_record.py'), '--live-session', '--request-file', str(request),
                '--runtime-manifest', str(runtime)],
                input=frame(1, json.dumps({'session_id': session}).encode()) + b''.join(packets) +
                      frame(3, json.dumps({'session_id': session,
                                           'reason_code': 'USER_FINISHED'}).encode()),
                capture_output=True, timeout=180)
            self.assertEqual(process.returncode, 0, process.stderr.decode(errors='replace'))
            events = [json.loads(line) for line in process.stdout.splitlines()]
            self.assertEqual(events[0]['final_asr_model_id'], 'qwen3-asr-0.6b-int8')
            self.assertTrue(any(e['kind'] == 'final' and e['segments'] for e in events))
            journal = data / 'runs' / job / run / 'live_transcript.journal.v2.jsonl'
            saved = read_prefix(journal)
            self.assertFalse(saved['damaged'])
            self.assertEqual(saved['entries'][0]['payload']['final_asr_model_id'],
                             'qwen3-asr-0.6b-int8')
            self.assertEqual([p.name for p in journal.parent.iterdir()], [journal.name])

    def test_v2_rejects_request_outside_bound_data_root_before_loading_models(self):
        with tempfile.TemporaryDirectory(prefix='timely-live-root-check-') as directory:
            data = Path(directory)
            other = data / 'other'; other.mkdir()
            runtime = data / 'runtime.json'
            runtime.write_text(json.dumps({'schema_version': 'runtime_manifest.v2',
                'protocol_major': 1, 'managed_data_root': str(other)}))
            request = data / 'request.json'
            request.write_text(json.dumps({'schema_version': 'live.session.request.v1',
                'managed_data_root': str(data)}))
            result = subprocess.run([str(ROOT / '.venv-demo/bin/python'), str(ROOT / 'src/timely_record.py'),
                '--live-session', '--request-file', str(request), '--runtime-manifest', str(runtime)],
                capture_output=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'LIVE_PATH_INVALID', result.stderr)
            self.assertFalse((data / 'runs').exists())

    def test_real_models_accept_silence_and_persist_only_text_metadata(self):
        with tempfile.TemporaryDirectory(prefix="timely-live-session-") as directory:
            data = Path(directory)
            job, run, session = (str(uuid.uuid4()) for _ in range(3))
            runtime = data / "runtime.json"
            runtime.write_text(json.dumps({"schema_version": "runtime_manifest.v2", "protocol_major": 1,
                "managed_data_root": str(data),
                "model_root": str(BASE), "speaker_runner_command": [str(SPEAKER)]}))
            request = data / "request.json"
            request.write_text(json.dumps({"schema_version": "live.session.request.v1",
                "job_id": job, "run_id": run, "session_id": session, "capture_index": 1,
                "managed_data_root": str(data), "remaining_capture_ms": 10000,
                "asr_strategy_id": "B1", "algorithm_config_sha256": AlgorithmConfig().digest(),
                "preview_model_root": str(PREVIEW)}))
            start = frame(1, json.dumps({"session_id": session}).encode())
            pcm = bytes(1600 * 4)
            audio = b''.join(frame(2, struct.pack('<16sQQIBBI', uuid.UUID(session).bytes,
                seq, seq * 1600, 16000, 1, 1, 1600) + pcm) for seq in range(10))
            stop = frame(3, json.dumps({"session_id": session, "reason_code": "USER_PAUSED"}).encode())
            process = subprocess.run([str(ROOT / '.venv-demo/bin/python'), str(ROOT / 'src/timely_record.py'),
                '--live-session', '--request-file', str(request), '--runtime-manifest', str(runtime)],
                input=start + audio + stop, capture_output=True, timeout=180)
            self.assertEqual(process.returncode, 0, process.stderr.decode(errors='replace'))
            events = [json.loads(line) for line in process.stdout.splitlines()]
            self.assertEqual([item['kind'] for item in events], ['ready', 'started', 'stopped'])
            journal = data / 'runs' / job / run / 'live_transcript.journal.v1.jsonl'
            prefix = read_prefix(journal)
            self.assertEqual(prefix['seq'], 2)
            self.assertEqual(prefix['hash'], events[-1]['journal_hash'])
            self.assertEqual([p.name for p in journal.parent.iterdir()], [journal.name])

    def test_real_speech_produces_durable_original_text_without_pcm_file(self):
        audio_path = ROOT / 'runs/probes/chinese_12s.wav'
        if not audio_path.is_file():
            self.skipTest('local 12-second smoke fixture unavailable')
        with tempfile.TemporaryDirectory(prefix='timely-live-speech-') as directory:
            data = Path(directory)
            job, run, session = (str(uuid.uuid4()) for _ in range(3))
            runtime = data / 'runtime.json'
            runtime.write_text(json.dumps({'schema_version': 'runtime_manifest.v2', 'protocol_major': 1,
                'managed_data_root': str(data),
                'model_root': str(BASE), 'speaker_runner_command': [str(SPEAKER)]}))
            request = data / 'request.json'
            request.write_text(json.dumps({'schema_version': 'live.session.request.v1',
                'job_id': job, 'run_id': run, 'session_id': session, 'capture_index': 1,
                'managed_data_root': str(data), 'remaining_capture_ms': 20000,
                'asr_strategy_id': 'B1', 'algorithm_config_sha256': AlgorithmConfig().digest(),
                'preview_model_root': str(PREVIEW)}))
            with wave.open(str(audio_path)) as source:
                self.assertEqual((source.getnchannels(), source.getframerate(), source.getsampwidth()), (1, 16000, 2))
                pcm = np.frombuffer(source.readframes(source.getnframes()), dtype='<i2').astype('<f4') / 32768
            frames = []
            for seq, start in enumerate(range(0, len(pcm), 1600)):
                chunk = pcm[start:start + 1600]
                frames.append(frame(2, struct.pack('<16sQQIBBI', uuid.UUID(session).bytes,
                    seq, start, 16000, 1, 1, len(chunk)) + chunk.astype('<f4').tobytes()))
            payload = frame(1, json.dumps({'session_id': session}).encode()) + b''.join(frames) + \
                frame(3, json.dumps({'session_id': session, 'reason_code': 'USER_PAUSED'}).encode())
            result = subprocess.run([str(ROOT / '.venv-demo/bin/python'), str(ROOT / 'src/timely_record.py'),
                '--live-session', '--request-file', str(request), '--runtime-manifest', str(runtime)],
                input=payload, capture_output=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            events = [json.loads(line) for line in result.stdout.splitlines()]
            finals = [event for event in events if event['kind'] == 'final']
            self.assertGreater(len(finals), 0)
            self.assertTrue(any(part['raw_asr_text'].strip()
                for event in finals for part in event['segments']))
            journal = data / 'runs' / job / run / 'live_transcript.journal.v1.jsonl'
            prefix = read_prefix(journal)
            self.assertFalse(prefix['damaged'])
            self.assertEqual([p.name for p in journal.parent.iterdir()], [journal.name])


if __name__ == '__main__':
    unittest.main()
