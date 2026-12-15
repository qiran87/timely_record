"""ST2 foreground word attribution; never erase acoustic overlap.

The pyannote exclusive timeline is only a proposal. A word owner also needs
the existing Nemotron timeline and the ASR word's original time interval.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import select
import subprocess
import time

import numpy as np


class ForegroundReviewError(RuntimeError):
    pass


class PyannoteForegroundClient:
    def __init__(self, command: list[str], model_dir: Path, cancel=None):
        if (not command or not Path(command[0]).is_file() or
                not model_dir.is_dir() or not (model_dir / 'config.yaml').is_file()):
            raise ForegroundReviewError('FOREGROUND_MODEL_MISSING')
        # This offline worker only uses OpenSSL for local library imports. A
        # frozen libcrypto may carry its build machine's openssl.cnf path;
        # opening that path can stall a cold installed launch on macOS.
        env = {**os.environ, 'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1',
               'OPENSSL_CONF': os.devnull}
        self.proc = subprocess.Popen([*command, '--model-dir', str(model_dir)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1, env=env)
        try:
            # A freshly installed frozen macOS runtime can spend several minutes
            # validating its bundled Torch libraries before emitting ready.
            deadline = time.monotonic() + 300
            while True:
                if cancel is not None and cancel.is_set():
                    raise ForegroundReviewError('FOREGROUND_MODEL_CANCELLED')
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ForegroundReviewError('FOREGROUND_MODEL_TIMEOUT')
                if select.select([self.proc.stdout], [], [], min(.2, remaining))[0]:
                    break
            ready = json.loads(self.proc.stdout.readline())
            if ready.get('kind') != 'ready' or cancel is not None and cancel.is_set():
                raise ForegroundReviewError('FOREGROUND_MODEL_NOT_READY')
        except (ValueError, AttributeError, ForegroundReviewError) as error:
            self.close()
            raise ForegroundReviewError('FOREGROUND_MODEL_NOT_READY') from error

    def review(self, pcm: np.ndarray, start_sample: int) -> dict:
        if self.proc.poll() is not None or self.proc.stdin is None or self.proc.stdout is None:
            raise ForegroundReviewError('FOREGROUND_WORKER_STOPPED')
        audio = np.asarray(pcm, dtype='<f4')
        request = {'start_sample': start_sample,
                   'pcm_f32le': base64.b64encode(audio.tobytes()).decode('ascii')}
        try:
            self.proc.stdin.write(json.dumps(request, separators=(',', ':')) + '\n')
            self.proc.stdin.flush()
            result = json.loads(self.proc.stdout.readline())
        except (BrokenPipeError, ValueError, AttributeError) as error:
            raise ForegroundReviewError('FOREGROUND_WORKER_FAILED') from error
        if result.get('kind') != 'result':
            raise ForegroundReviewError(result.get('error', 'FOREGROUND_WORKER_FAILED'))
        return result

    def close(self):
        if getattr(self, 'proc', None) is None:
            return
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2)
        for stream in (self.proc.stdin, self.proc.stdout):
            if stream:
                stream.close()


def overlap_length(a: int, b: int, c: int, d: int) -> int:
    return max(0, min(b, d) - max(a, c))


def needs_right_context_retry(item: dict, window_end_ms: int) -> bool:
    """Retry only a short overlap word cut off by the review window's right edge."""
    return (item['initial_status'] == 'overlap' and
            80 <= item['end_ms'] - item['start_ms'] <= 600 and
            item['reason'] == 'insufficient_bilateral_support' and
            item.get('right_support_ms', 0) < 160 and
            item['end_ms'] + 2000 > window_end_ms)


def propose_foreground_spans(spans: list[dict], runs: list[dict],
                             exclusive: list[dict],
                             diagnostics: list[dict] | None = None) -> tuple[list[dict], int]:
    """Propose only ambiguous-to-single-owner edits; confirmed owners are immutable.

    At least 80% of the word must be covered by one exclusive label. Its
    mapping needs clean Nemotron support on BOTH sides of the word as well as
    >=1200 ms total support. Any already confirmed subpart inside the span
    prevents rewriting that mixed-evidence span as a single owner.
    """
    revised = [span.copy() for span in spans]
    accepted = 0
    for span in revised:
        if span['speaker_status'] not in ('overlap', 'unknown'):
            continue
        start, end = span['canonical_sample_start'], span['canonical_sample_end']
        duration = end - start
        audit = {'start_ms': start // 16, 'end_ms': end // 16,
                 'initial_status': span['speaker_status']}
        def finish(reason, **evidence):
            if diagnostics is not None:
                diagnostics.append({**audit, 'reason': reason, **evidence})
        if duration < 80 * 16:
            finish('short_span')
            continue
        labels = {}
        for turn in exclusive:
            amount = overlap_length(start, end, turn['sample_start'], turn['sample_end'])
            if amount:
                labels[turn['speaker']] = labels.get(turn['speaker'], 0) + amount
        if not labels:
            finish('no_exclusive_coverage')
            continue
        label, covered = max(labels.items(), key=lambda item: item[1])
        if covered < .8 * duration or covered <= duration - covered:
            finish('insufficient_exclusive_coverage', covered_ms=covered // 16,
                   duration_ms=duration // 16)
            continue
        competing_in_word = any(
            run['speaker_status'] == 'assigned' and run.get('evidence_complete') and
            overlap_length(start, end, run['sample_start'], run['sample_end']) > 0
            for run in runs)
        if competing_in_word:
            finish('confirmed_speaker_inside_word')
            continue
        # Map the local anonymous pyannote label through nearby, independently
        # confirmed Nemotron speech. Do not infer identity from text continuity.
        neighborhood_start = max(0, start - 2 * 16000)
        neighborhood_end = end + 2 * 16000
        support = {}
        left_support = {}
        right_support = {}
        for turn in exclusive:
            if turn['speaker'] != label:
                continue
            for run in runs:
                if (run['speaker_status'] != 'assigned' or
                        not run.get('evidence_complete') or len(run['speaker_ids']) != 1):
                    continue
                a = max(neighborhood_start, turn['sample_start'], run['sample_start'])
                b = min(neighborhood_end, turn['sample_end'], run['sample_end'])
                if b <= a:
                    continue
                speaker = run['speaker_ids'][0]
                support[speaker] = support.get(speaker, 0) + b - a
                if b <= start:
                    left_support[speaker] = left_support.get(speaker, 0) + b - a
                if a >= end:
                    right_support[speaker] = right_support.get(speaker, 0) + b - a
        if not support:
            finish('no_confirmed_identity_support')
            continue
        ranked = sorted(support.items(), key=lambda item: item[1], reverse=True)
        owner, amount = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 0
        evidence = {'candidate_owner': owner, 'left_support_ms': left_support.get(owner, 0) // 16,
                    'right_support_ms': right_support.get(owner, 0) // 16,
                    'total_support_ms': amount // 16, 'runner_up_support_ms': runner_up // 16}
        if amount < 1200 * 16 or amount < 3 * runner_up:
            finish('insufficient_identity_margin', **evidence)
            continue
        if left_support.get(owner, 0) < 160 * 16 or right_support.get(owner, 0) < 160 * 16:
            finish('insufficient_bilateral_support', **evidence)
            continue
        # A sub-second acknowledgement can belong to the other person even
        # when a long-window exclusive view follows the surrounding speaker.
        # Keep it uncertain if an independently confirmed competing turn is
        # immediately adjacent. This is an abstention, never a forced owner.
        if duration <= 600 * 16 and any(
                run['speaker_status'] == 'assigned' and
                run.get('evidence_complete') and
                run['speaker_ids'] != [owner] and
                overlap_length(start - 600 * 16, end + 600 * 16,
                               run['sample_start'], run['sample_end']) > 0
                for run in runs):
            finish('short_reply_competitor_nearby', **evidence)
            continue
        span['speaker_status'] = 'assigned'
        span['speaker_ids'] = [owner]
        span['time_evidence'] = 'aligned_acoustic'
        accepted += 1
        finish('accepted', **evidence)
    return revised, accepted
