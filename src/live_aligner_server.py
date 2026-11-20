"""Offline, memory-only Qwen word aligner subprocess for opt-in ST2.

The desktop inference interpreter owns this process. It receives bounded PCM
over stdin and returns token times; it never writes PCM or contacts the network.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
import sys

import numpy as np
import torch
from qwen_asr import Qwen3ForcedAligner


def emit(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n')
    sys.stdout.flush()


def serve(model_dir: Path):
    if not model_dir.is_dir():
        emit({'kind': 'error', 'code': 'MODEL_NOT_READY'})
        return 2
    torch.set_num_threads(2)
    try:
        model = Qwen3ForcedAligner.from_pretrained(str(model_dir), dtype=torch.float32, device_map='cpu')
    except Exception:
        emit({'kind': 'error', 'code': 'MODEL_NOT_READY'})
        return 2
    emit({'kind': 'ready', 'schema_version': 'live.aligner.v1'})
    for line in sys.stdin:
        try:
            if len(line) > 800000:
                raise ValueError('request too large')
            value = json.loads(line)
            if value.get('kind') == 'stop':
                return 0
            raw = base64.b64decode(value['pcm_b64'], validate=True)
            pcm = np.frombuffer(raw, dtype='<f4')
            if (not 0 < len(pcm) <= 8*16000 or not np.isfinite(pcm).all() or
                    not isinstance(value['text'], str) or not 0 < len(value['text']) <= 1000 or
                    not isinstance(value['sample_start'], int)):
                raise ValueError('invalid request')
            aligned = model.align(audio=(pcm, 16000), text=value['text'], language='Chinese')[0]
            start = value['sample_start']
            emit({'kind': 'aligned', 'tokens': [{'text': item.text,
                  'sample_start': start + round(item.start_time * 16000),
                  'sample_end': start + round(item.end_time * 16000)} for item in aligned]})
        except Exception:
            emit({'kind': 'error', 'code': 'ALIGNMENT_UNRELIABLE'})
    return 0


def main():
    if len(sys.argv) != 2:
        return 2
    return serve(Path(sys.argv[1]))


if __name__ == '__main__':
    raise SystemExit(main())
