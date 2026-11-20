"""Bounded IPC client for an opt-in local forced aligner."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import select
import subprocess


class LiveAlignerError(RuntimeError):
    pass


class LiveAlignerClient:
    def __init__(self, worker_command: list[str], model: Path, *, startup_timeout: int = 45):
        if (not isinstance(worker_command, list) or not worker_command or
                any(not isinstance(part, str) or not part for part in worker_command) or
                not Path(worker_command[0]).is_absolute() or not Path(worker_command[0]).is_file() or
                not model.is_absolute() or not (model / 'model.safetensors').is_file()):
            raise LiveAlignerError('MODEL_NOT_READY')
        env = os.environ.copy()
        env.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_DATASETS_OFFLINE='1')
        self.process = subprocess.Popen([*worker_command, 'live-align-server',
            '--model-dir', str(model)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, bufsize=0)
        try:
            result = self._read(startup_timeout)
            if result.get('kind') != 'ready':
                raise LiveAlignerError('MODEL_NOT_READY')
        except BaseException:
            self.close()
            raise

    def _read(self, timeout):
        ready, _, _ = select.select([self.process.stdout], [], [], timeout)
        if not ready:
            raise LiveAlignerError('ALIGNMENT_TIMEOUT')
        line = self.process.stdout.readline()
        if not line:
            raise LiveAlignerError('ALIGNMENT_WORKER_LOST')
        return json.loads(line)

    def align(self, samples, text: str, sample_start: int, *, timeout: int = 20):
        import numpy as np
        pcm = np.ascontiguousarray(samples, dtype='<f4')
        if pcm.ndim != 1 or not 0 < len(pcm) <= 8*16000 or not 0 < len(text) <= 1000:
            raise LiveAlignerError('ALIGNMENT_UNRELIABLE')
        payload = {'kind': 'align', 'pcm_b64': base64.b64encode(pcm.tobytes()).decode('ascii'),
                   'text': text, 'sample_start': sample_start}
        self.process.stdin.write((json.dumps(payload, ensure_ascii=False) + '\n').encode())
        self.process.stdin.flush()
        result = self._read(timeout)
        if result.get('kind') != 'aligned':
            raise LiveAlignerError(result.get('code', 'ALIGNMENT_UNRELIABLE'))
        return result['tokens']

    def close(self):
        process = getattr(self, 'process', None)
        if process is None:
            return
        try:
            if process.poll() is None:
                process.stdin.write(b'{"kind":"stop"}\n')
                process.stdin.flush()
                process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait(timeout=2)
        finally:
            for pipe in (process.stdin, process.stdout):
                if pipe:
                    pipe.close()
            self.process = None
