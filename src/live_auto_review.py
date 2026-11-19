"""Review an archived live result and publish bounded corrections automatically."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import uuid

from live_audio_review_contract import digest, managed_path
from live_boundary_review import POLICY_VERSION, execute as review_audio
from live_review_publish import publish
from live_reviewed_transcript import automatic_boundary_decisions


SENSE_DIR = 'asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17'
SUMMARY_NAME = 'summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf'


def execute(request_path: Path, runtime: dict) -> dict:
    if not request_path.is_absolute() or not request_path.is_file() or request_path.is_symlink():
        raise ValueError('Invalid live auto-review request path')
    request = json.loads(request_path.read_text(encoding='utf-8'))
    required = {'schema_version', 'managed_data_root', 'job_id', 'parent_run_id',
                'new_run_id', 'summary_lang', 'meeting_date'}
    if (set(request) != required or request['schema_version'] != 'live.auto_review.request.v1' or
            request['managed_data_root'] != runtime.get('managed_data_root') or
            request['summary_lang'] not in ('zh', 'en', 'bilingual')):
        raise ValueError('Invalid live auto-review request')
    root = Path(request['managed_data_root'])
    job, parent, new = request['job_id'], request['parent_run_id'], request['new_run_id']
    if any(str(uuid.UUID(value)) != value for value in (job, parent, new)) or new == parent:
        raise ValueError('Invalid live auto-review run identity')
    parent_path = managed_path(root, f'runs/{job}/{parent}/run_manifest.json')
    parent_manifest = json.loads(parent_path.read_text(encoding='utf-8'))
    archive_rel = f'outputs/{job}/{parent}/audio_archive.v1.json'
    archive_path = managed_path(root, archive_rel)
    policy_hash = sha256(POLICY_VERSION.encode('ascii')).hexdigest()
    review_request = {'schema_version': 'live.audio_review.request.experimental.v1',
        'job_id': job, 'parent_run_id': parent,
        'parent_text_input_hash': parent_manifest['text_input_hash'],
        'archive_manifest_relpath': archive_rel,
        'archive_manifest_sha256': digest(archive_path),
        'review_policy_sha256': policy_hash}
    sidecar = root / 'reviews' / job / parent / new
    if any(path.is_symlink() for path in
           (root / 'reviews', root / 'reviews' / job,
            root / 'reviews' / job / parent, sidecar)):
        raise ValueError('Unsafe review sidecar path')
    sidecar.mkdir(parents=True, exist_ok=True, mode=0o700)
    review_path = sidecar / 'boundary_review.v1.json'
    approval_path = sidecar / 'boundary_approval.v1.json'
    model_root = Path(runtime['model_root'])
    review = review_audio(review_request, root, model_root / SENSE_DIR / 'model.int8.onnx',
        model_root / SENSE_DIR / 'tokens.txt', review_path,
        max_boundaries=16, max_audio_seconds_per_minute=24,
        llama=Path(runtime['llama_path']), context_model=model_root / SUMMARY_NAME,
        max_context_sites=8)
    transcript_path = managed_path(root, f'runs/{job}/{parent}/transcript.json')
    transcript = json.loads(transcript_path.read_text(encoding='utf-8'))
    decisions = automatic_boundary_decisions(transcript, review)
    if not decisions:
        return {'schema_version': 'live.auto_review.result.v1', 'outcome': 'abstained',
            'job_id': job, 'parent_run_id': parent, 'new_run_id': None,
            'edited_boundaries': 0}
    approval = {'schema_version': 'live.boundary_approval.v1',
        'job_id': job, 'parent_run_id': parent,
        'parent_text_input_hash': review['parent_text_input_hash'],
        'review_id': review['review_id'], 'review_sha256': digest(review_path),
        'parent_manifest_sha256': digest(parent_path),
        'approval_basis': 'automatic_acoustic_context_v1', 'decisions': decisions}
    if approval_path.exists():
        if json.loads(approval_path.read_text(encoding='utf-8')) != approval:
            raise ValueError('Auto-review approval changed')
    else:
        temporary = approval_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(approval, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temporary.rename(approval_path)
    existing = root / 'runs' / job / new / 'run_manifest.json'
    if existing.exists():
        manifest = json.loads(existing.read_text(encoding='utf-8'))
        if (manifest.get('reviewed_from_run_id') != parent or
                manifest.get('review_artifact_hashes', {}).get('boundary_approval.v1.json') != digest(approval_path)):
            raise ValueError('Existing reviewed run has different provenance')
        result = {'run_id': new, 'output_dir': manifest['output_dir'],
                  'edited_boundaries': len(decisions), 'manifest_sha256': digest(existing)}
    else:
        result = publish(root, job, parent, new, review_path, approval_path,
            model_root=model_root, llama_path=Path(runtime['llama_path']),
            summary_lang=request['summary_lang'], meeting_date=request['meeting_date'])
    return {'schema_version': 'live.auto_review.result.v1', 'outcome': 'published',
        'parent_run_id': parent, **result}
