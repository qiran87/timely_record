"""Offline, persistent pyannote worker for ST2 acoustic review."""
from __future__ import annotations

import argparse
import base64
import json
import sys

def segments(annotation, start_sample):
    result = []
    for turn, speaker in annotation:
        a = start_sample + round(turn.start * 16000)
        b = start_sample + round(turn.end * 16000)
        if b > a:
            result.append({'sample_start': a, 'sample_end': b, 'speaker': speaker})
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model-dir', required=True)
    args = parser.parse_args()
    # Let the frozen executable answer --help before importing Torch/pyannote.
    # Importing them may trigger macOS font discovery and take minutes.
    import numpy as np
    import torch
    from pyannote.audio import Pipeline
    torch.set_num_threads(4)
    pipeline = Pipeline.from_pretrained(args.model_dir)
    print(json.dumps({'kind': 'ready'}), flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            pcm = np.frombuffer(base64.b64decode(request['pcm_f32le'], validate=True), dtype='<f4')
            if not 16000 <= len(pcm) <= 10 * 16000 or not np.isfinite(pcm).all():
                raise ValueError('Invalid foreground audio window')
            audio = torch.from_numpy(pcm.copy())[None, :]
            result = pipeline({'waveform': audio, 'sample_rate': 16000})
            print(json.dumps({'kind': 'result',
                'start_sample': request['start_sample'],
                'regular': segments(result.speaker_diarization, request['start_sample']),
                'exclusive': segments(result.exclusive_speaker_diarization, request['start_sample'])},
                separators=(',', ':')), flush=True)
        except Exception as error:
            print(json.dumps({'kind': 'error', 'error': type(error).__name__}), flush=True)


if __name__ == '__main__':
    main()
