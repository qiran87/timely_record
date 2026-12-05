"""Publish an immutable, human-approved revision of a completed live result.

The source run and its acoustic journal are never changed. No lexical candidate
is published without a source-bound approval file supplied to this command.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone as utc_timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import uuid

import timely_record as core
from live_audio_review_contract import digest, managed_path
from live_journal import canonical
from live_finalize import (DOCUMENTS, SECTIONS, _atomic_json,
                           build_live_readable_blocks_v3, render_live_documents)
from live_readable_l37 import NoPreviewSpeaker
from live_readable_turns import build_readable_turns_v1
from live_reviewed_transcript import apply_approved_boundary_edits
from readable_transcript import display_text


def _uuid(value):
    try:
        return str(uuid.UUID(value)) if str(uuid.UUID(value)) == value else None
    except (TypeError, ValueError):
        return None


def _write_document(path: Path, content: str):
    with path.open('x', encoding='utf-8') as target:
        target.write(content)
        target.flush()
        os.fsync(target.fileno())


def publish(managed_root: Path, job_id: str, parent_run_id: str, new_run_id: str,
            review_path: Path, approval_path: Path, *, model_root: Path,
            llama_path: Path, summary_lang: str = 'zh', meeting_date: str | None = None,
            timezone: str | None = None) -> dict:
    if (not managed_root.is_absolute() or not managed_root.is_dir() or
            managed_root.is_symlink() or not all(_uuid(value) for value in
            (job_id, parent_run_id, new_run_id)) or parent_run_id == new_run_id or
            summary_lang not in ('zh', 'en', 'bilingual') or
            not review_path.is_file() or review_path.is_symlink() or
            not approval_path.is_file() or approval_path.is_symlink()):
        raise ValueError('Invalid reviewed result request')
    model = model_root / 'summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
    if not model.is_file() or not llama_path.is_file():
        raise ValueError('Summary model or runtime missing')
    parent_prefix = f'runs/{job_id}/{parent_run_id}'
    source_output_prefix = f'outputs/{job_id}/{parent_run_id}'
    parent_manifest_path = managed_path(managed_root, f'{parent_prefix}/run_manifest.json')
    parent_manifest = json.loads(parent_manifest_path.read_text(encoding='utf-8'))
    if (parent_manifest.get('schema_version') not in ('4.0', '4.1', '4.2') or
            parent_manifest.get('job_id') != job_id or
            parent_manifest.get('run_id') != parent_run_id or
            parent_manifest.get('status') not in ('completed', 'completed_with_warnings') or
            parent_manifest.get('audio_policy') != 'archived' or
            parent_manifest.get('output_dir') != str(managed_root / source_output_prefix)):
        raise ValueError('Parent is not a completed archived live result')
    transcript_path = managed_path(managed_root, f'{parent_prefix}/transcript.json')
    if digest(transcript_path) != parent_manifest.get('artifact_hashes', {}).get('transcript.json'):
        raise ValueError('Parent transcript hash mismatch')
    transcript = json.loads(transcript_path.read_text(encoding='utf-8'))
    review = json.loads(review_path.read_text(encoding='utf-8'))
    approval = json.loads(approval_path.read_text(encoding='utf-8'))
    if (review.get('archive_manifest_sha256') is None or
            approval.get('review_sha256') != digest(review_path) or
            approval.get('job_id') != job_id or
            approval.get('parent_manifest_sha256') != digest(parent_manifest_path)):
        raise ValueError('Approval is not bound to the exact source result and review')
    archive_path = managed_path(managed_root, f'{source_output_prefix}/audio_archive.v1.json')
    if digest(archive_path) != review['archive_manifest_sha256']:
        raise ValueError('Archived audio changed since review')
    archive = json.loads(archive_path.read_text(encoding='utf-8'))
    if (archive.get('schema_version') != 'audio_archive.v1' or
            archive.get('job_id') != job_id or archive.get('complete') is not True or
            archive.get('wav_relpath') != f'{source_output_prefix}/meeting_recording.wav'):
        raise ValueError('Archived audio manifest mismatch')
    wav_path = managed_path(managed_root, archive['wav_relpath'])
    if digest(wav_path) != archive.get('wav_sha256') or wav_path.stat().st_size != archive.get('wav_size_bytes'):
        raise ValueError('Archived audio hash mismatch')
    revised, ledger = apply_approved_boundary_edits(transcript, review, approval)
    revised_transcript = deepcopy(transcript)
    span_contract = transcript.get('schema_version') == '3.1'
    if span_contract:
        changed = {tuple(ref) for edit in ledger for ref in
                   (edit['left_ref'], edit['right_ref'])}
        for segment in revised:
            if (segment['session_id'], segment['id']) in changed:
                # The approved text edit invalidates every old byte offset.
                segment['speaker_spans'] = [{
                    'char_byte_start': 0,
                    'char_byte_end': len(segment['text'].encode('utf-8')),
                    'canonical_sample_start': segment['canonical_sample_start'],
                    'canonical_sample_end': segment['canonical_sample_end'],
                    'speaker_status': 'unknown', 'speaker_ids': [],
                    'time_evidence': 'invalidated_text_revision'}]
    revised_transcript['segments'] = revised
    reviewed_text_hash = sha256(canonical([{'session_id': item['session_id'],
        'segment_id': item['id'], 'text': item['text']} for item in revised])).hexdigest()
    revised_transcript['reviewed_text_sha256'] = reviewed_text_hash
    run = managed_root / 'runs' / job_id / new_run_id
    output = managed_root / 'outputs' / job_id / new_run_id
    run_staging = run.with_name(f'.{new_run_id}.review-staging')
    output_staging = output.with_name(f'.{new_run_id}.review-staging')
    if any(path.exists() or path.is_symlink() for path in (run, output, run_staging, output_staging)):
        raise ValueError('Reviewed run already exists')
    if any(path.is_symlink() for path in (run.parent, output.parent)):
        raise ValueError('Unsafe result parent')
    run.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    run_staging.mkdir(mode=0o700)
    try:
        _atomic_json(run_staging / 'transcript.json', revised_transcript)
        _atomic_json(run_staging / 'reviewed_edits.v1.json', {
            'schema_version': 'live.reviewed_edits.v1', 'parent_run_id': parent_run_id,
            'parent_manifest_sha256': digest(parent_manifest_path),
            'review_sha256': digest(review_path), 'approval_sha256': digest(approval_path),
            'edits': ledger})
        shutil.copyfile(review_path, run_staging / 'boundary_review.v1.json')
        shutil.copyfile(approval_path, run_staging / 'boundary_approval.v1.json')
        readable_name = 'readable_blocks.v3.json' if span_contract else 'readable_blocks.v2.json'
        source_readable = managed_path(managed_root, f'{parent_prefix}/{readable_name}')
        if digest(source_readable) != parent_manifest.get('artifact_hashes', {}).get(readable_name):
            raise ValueError('Parent readable blocks hash mismatch')
        source_blocks = json.loads(source_readable.read_text(encoding='utf-8'))
        if source_blocks.get('schema_version') != ('readable_blocks.v3' if span_contract else 'readable_blocks.v2'):
            raise ValueError('Parent readable blocks contract mismatch')
        if span_contract:
            if source_blocks.get('blocks') != build_live_readable_blocks_v3(transcript['segments'], []):
                raise ValueError('Parent readable spans differ from transcript')
            readable = build_live_readable_blocks_v3(revised, [])
            projection = None
            if revised:
                try:
                    projection = build_readable_turns_v1(revised_transcript, readable)
                except NoPreviewSpeaker:
                    pass
            if projection is not None:
                _atomic_json(run_staging / 'readable_turns.v1.json', projection)
        else:
            readable = deepcopy(source_blocks['blocks'])
            by_ref = {(item['session_id'], item['id']): item for item in revised}
            covered = []
            for block in readable:
                refs = [(ref['session_id'], ref['segment_id']) for ref in block['source_refs']]
                if any(ref not in by_ref for ref in refs):
                    raise ValueError('Parent readable block has unknown source')
                covered.extend(refs)
                block['text'] = display_text([{'text': by_ref[ref]['text']} for ref in refs])
            if covered != [(item['session_id'], item['id']) for item in revised]:
                raise ValueError('Parent readable blocks do not cover source order')
        _atomic_json(run_staging / readable_name, {
            'schema_version': 'readable_blocks.v3' if span_contract else 'readable_blocks.v2',
            'blocks': readable})
        parent_summary_path = managed_path(managed_root, f'{parent_prefix}/summary_input.json')
        parent_duration = json.loads(parent_summary_path.read_text(encoding='utf-8')).get('duration_ms')
        minimum_duration = max((item['end_ms'] for item in revised), default=0)
        if (type(parent_duration) is not int or
                not minimum_duration <= parent_duration <= 3_600_000):
            raise ValueError('Parent summary duration invalid')
        summary_segments = []
        for index, item in enumerate(revised, 1):
            status, ids, flags = item['speaker_status'], item['speaker_ids'], item['flags']
            if span_contract:
                labels = {(span['speaker_status'], tuple(span['speaker_ids']))
                          for span in item['speaker_spans']}
                if len(labels) == 1:
                    status, ids = next(iter(labels))
                    ids = list(ids)
                else:
                    status, ids = 'unknown', []
                    flags = [*flags, 'speaker_mixed_span']
            summary_segments.append({'id': f'seg_{index:04d}', 'start_ms': item['start_ms'],
                'end_ms': item['end_ms'], 'speaker_ids': ids,
                'speaker_status': status, 'language': item['language'],
                'text': item['text'], 'flags': flags})
        summary_input = {'schema_version': '1.0',
            'input_sha256': transcript['text_input_hash'],
            'reviewed_text_sha256': reviewed_text_hash,
            'duration_ms': parent_duration,
            'segments': summary_segments}
        _atomic_json(run_staging / 'summary_input.json', summary_input)
        summary_work = run_staging / 'summary_work'
        summary_work.mkdir()
        shutil.copyfile(run_staging / 'summary_input.json', summary_work / 'transcript.json')
        config = {'summary': 'llama_cpp_desktop', 'summary_window_chars': 4000,
                  'summary_max_tokens': 1800, 'summary_max_items_per_section': 8,
                  'summary_text_chars': 100, 'summary_skip_global_merge': True,
                  'summary_checkpoint_dir': str(managed_root / 'runs' / job_id / 'summary_checkpoint')}
        core.summary_stage(summary_work, config, {
            'summary_runtime': {'path': str(llama_path)}, 'summary': {'path': str(model)}},
            summary_lang, meeting_date, timezone)
        minutes = core.read(summary_work / 'minutes.json')
        ref_map = {item['id']: {'session_id': segment['session_id'], 'segment_id': segment['id']}
                   for item, segment in zip(summary_input['segments'], revised)}
        for key, _ in SECTIONS:
            for claim in minutes.get(key, []):
                claim['segment_refs'] = [ref_map[ref] for ref in claim.pop('segment_ids', [])]
        minutes['source_kind'] = 'live_microphone'
        _atomic_json(run_staging / 'minutes.json', minutes)
        output_staging.mkdir(mode=0o700)
        documents = render_live_documents(revised_transcript, readable, minutes,
                                          projection if span_contract else None)
        for name, content in documents.items():
            _write_document(output_staging / name, content)
        shutil.copyfile(wav_path, output_staging / 'meeting_recording.wav')
        if digest(output_staging / 'meeting_recording.wav') != archive['wav_sha256']:
            raise ValueError('Audio changed during publication')
        derived_archive = {**archive,
            'wav_relpath': f'outputs/{job_id}/{new_run_id}/meeting_recording.wav'}
        _atomic_json(output_staging / 'audio_archive.v1.json', derived_archive)
        artifact_names = ['transcript.json', 'minutes.json', readable_name]
        if span_contract and projection is not None:
            artifact_names.append('readable_turns.v1.json')
        manifest = {**parent_manifest, 'run_id': new_run_id,
            'schema_version': ('4.2' if projection is not None else '4.1') if span_contract else '4.0',
            'status': 'completed_with_warnings' if span_contract and any(
                span['speaker_status'] != 'assigned' for item in revised
                for span in item['speaker_spans']) else parent_manifest['status'],
            'command_id': str(uuid.uuid4()), 'output_dir': str(output),
            'output_hashes': {name: digest(output_staging / name) for name in DOCUMENTS},
            'artifact_hashes': {name: digest(run_staging / name) for name in artifact_names},
            'manifest_revision': 1, 'finished_at': datetime.now(utc_timezone.utc).isoformat(),
            'reviewed_from_run_id': parent_run_id,
            'reviewed_text_sha256': reviewed_text_hash,
            'reviewed_edits_sha256': digest(run_staging / 'reviewed_edits.v1.json'),
            'review_artifact_hashes': {name: digest(run_staging / name) for name in
                ('boundary_review.v1.json', 'boundary_approval.v1.json', 'reviewed_edits.v1.json')}}
        if span_contract:
            manifest['readable_projection'] = ('readable_turns.v1' if projection is not None
                                               else 'no_source_speaker_anchor')
        _atomic_json(run_staging / 'run_manifest.json', manifest)
        output_staging.rename(output)
        run_staging.rename(run)
        return {'job_id': job_id, 'run_id': new_run_id, 'output_dir': str(output),
                'edited_boundaries': len(ledger), 'manifest_sha256': digest(run / 'run_manifest.json')}
    except BaseException:
        shutil.rmtree(run_staging, ignore_errors=True)
        shutil.rmtree(output_staging, ignore_errors=True)
        if output.exists() and not run.exists():
            shutil.rmtree(output)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('managed-root', 'job-id', 'parent-run-id', 'new-run-id',
                 'review-file', 'approval-file', 'model-root', 'llama-path'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--summary-lang', choices=('zh', 'en', 'bilingual'), default='zh')
    parser.add_argument('--meeting-date')
    parser.add_argument('--timezone')
    args = parser.parse_args()
    result = publish(Path(args.managed_root).resolve(), args.job_id, args.parent_run_id,
        args.new_run_id, Path(args.review_file).resolve(), Path(args.approval_file).resolve(),
        model_root=Path(args.model_root).resolve(), llama_path=Path(args.llama_path).resolve(),
        summary_lang=args.summary_lang, meeting_date=args.meeting_date, timezone=args.timezone)
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))


if __name__ == '__main__':
    main()
