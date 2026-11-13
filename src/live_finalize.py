"""Finalize a live job from durable confirmed text only; no audio input."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import uuid

from live_journal import canonical, read_prefix

DOCUMENTS = ("meeting_transcript.md", "meeting_readable_transcript.md", "meeting_minutes.md")
SECTIONS = (("abstract", "摘要"), ("topics", "主题"), ("decisions", "决定"),
            ("action_items", "待办"), ("risks", "风险"), ("open_questions", "未决问题"))


class LiveFinalizeError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _uuid(value):
    try:
        if str(uuid.UUID(value)) == value:
            return value
    except (ValueError, TypeError):
        pass
    raise LiveFinalizeError("LIVE_FINALIZE_REQUEST_INVALID")


def _atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('x', encoding='utf-8') as target:
        json.dump(value, target, ensure_ascii=False, indent=2)
        target.write('\n')
        target.flush(); os.fsync(target.fileno())
    temporary.rename(path)


def _digest(path):
    h = sha256()
    with path.open('rb') as source:
        while chunk := source.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def freeze_input(request):
    root = Path(request['managed_data_root'])
    job_id = _uuid(request['job_id'])
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise LiveFinalizeError('LIVE_FINALIZE_REQUEST_INVALID')
    sessions = request.get('ordered_capture_sessions')
    if not isinstance(sessions, list) or not 1 <= len(sessions) <= 256:
        raise LiveFinalizeError('LIVE_FINALIZE_REQUEST_INVALID')
    frozen = []
    seen = set()
    for index, spec in enumerate(sessions, 1):
        if spec.get('capture_index') != index:
            raise LiveFinalizeError('LIVE_SESSION_ORDER_INVALID')
        session_id, run_id = _uuid(spec['session_id']), _uuid(spec['run_id'])
        if session_id in seen:
            raise LiveFinalizeError('LIVE_SESSION_ORDER_INVALID')
        seen.add(session_id)
        path = root / 'runs' / job_id / run_id / 'live_transcript.journal.v1.jsonl'
        if any(parent.is_symlink() for parent in (path, path.parent, path.parent.parent)):
            raise LiveFinalizeError('LIVE_PATH_INVALID')
        prefix = read_prefix(path)
        if prefix['seq'] != spec.get('expected_journal_seq') or prefix['hash'] != spec.get('expected_journal_hash'):
            raise LiveFinalizeError('JOURNAL_WATERMARK_MISMATCH')
        if prefix['damaged'] and spec.get('close_state') != 'recovered_prefix':
            raise LiveFinalizeError('JOURNAL_CORRUPT')
        if spec.get('close_state') == 'stopped' and (not prefix['entries'] or prefix['entries'][-1]['kind'] != 'stopped'):
            raise LiveFinalizeError('JOURNAL_NOT_STOPPED')
        if spec.get('close_state') not in ('stopped', 'recovered_prefix'):
            raise LiveFinalizeError('LIVE_FINALIZE_REQUEST_INVALID')
        frozen.append({'capture_index': index, 'session_id': session_id, 'run_id': run_id,
                       'close_state': spec['close_state'], 'journal_seq': prefix['seq'],
                       'journal_hash': prefix['hash'], 'entries': prefix['entries'],
                       'warning_codes': spec.get('warning_codes', [])})
    digest = sha256(canonical([{'capture_index': s['capture_index'], 'session_id': s['session_id'],
        'run_id': s['run_id'], 'journal_seq': s['journal_seq'], 'journal_hash': s['journal_hash']}
        for s in frozen])).hexdigest()
    if request.get('text_input_hash') != digest:
        raise LiveFinalizeError('TEXT_INPUT_HASH_MISMATCH')
    return frozen, digest


def _render_minutes(minutes):
    lines = ['# 会议纪要', '']
    for key, title in SECTIONS:
        lines.extend([f'## {title}', ''])
        entries = minutes.get(key, [])
        if not entries:
            lines.extend(['未提及。', ''])
        for item in entries:
            texts = item.get('texts') or item.get('task_texts') or {}
            lines.append('- ' + (texts.get('zh') or texts.get('en') or '待核对'))
            refs = item.get('segment_refs', [])
            if refs:
                lines.append('  - 来源：' + '、'.join(f"{r['session_id']} / {r['segment_id']}" for r in refs))
            lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def _speaker_label(segment):
    if segment['speaker_status'] == 'assigned' and segment['speaker_ids']:
        return f"第 {segment['capture_index']} 段 · " + '、'.join(segment['speaker_ids'])
    if segment['speaker_status'] == 'overlap':
        return '多人同时说话 · 待核对'
    return '说话人待核对'


def execute(core, request_path: str, runtime: dict) -> int:
    path = Path(request_path)
    if not path.is_absolute() or not path.is_file() or path.is_symlink():
        raise LiveFinalizeError('LIVE_FINALIZE_REQUEST_INVALID')
    request = json.loads(path.read_text(encoding='utf-8'))
    archived = request.get('schema_version') == 'live_task.finalize.request.v2'
    if request.get('schema_version') not in ('live_task.finalize.request.v1',
                                             'live_task.finalize.request.v2') or (archived and
            request.get('audio_policy') != 'archived'):
        raise LiveFinalizeError('LIVE_FINALIZE_REQUEST_INVALID')
    if (runtime.get('schema_version') == 'runtime_manifest.v2' and
            request.get('managed_data_root') != runtime.get('managed_data_root')):
        raise LiveFinalizeError('LIVE_PATH_INVALID')
    root = Path(request['managed_data_root'])
    job_id, final_id = _uuid(request['job_id']), _uuid(request['final_run_id'])
    _uuid(request['command_id'])
    if request.get('summary_lang') not in ('zh', 'en', 'bilingual'):
        raise LiveFinalizeError('LIVE_FINALIZE_REQUEST_INVALID')
    frozen, text_hash = freeze_input(request)
    has_final = any(item['kind'] == 'final' and item['payload'].get('segments')
                    for capture in frozen for item in capture['entries'])
    has_gap = any(item['kind'] == 'gap' for capture in frozen for item in capture['entries'])
    if (has_gap or any(c['close_state'] == 'recovered_prefix' for c in frozen)) and not has_final:
        raise LiveFinalizeError('NO_CONFIRMED_TEXT')
    run = root / 'runs' / job_id / final_id
    output = root / 'outputs' / job_id / final_id
    if request.get('output_dir') != str(output):
        raise LiveFinalizeError('LIVE_FINALIZE_REQUEST_INVALID')
    if any(p.is_symlink() for p in (run, run.parent, output, output.parent)):
        raise LiveFinalizeError('LIVE_PATH_INVALID')
    manifest_path = run / 'run_manifest.json'
    if manifest_path.exists():
        manifest = core.read(manifest_path)
        if (manifest.get('command_id') == request['command_id'] and
            manifest.get('text_input_hash') == text_hash and
            manifest.get('status') in ('completed', 'completed_with_warnings', 'completed_no_speech')):
            print(json.dumps({'schema_version': 'live_task.finalize.result.v2' if archived else
                'live_task.finalize.result.v1', 'final_run_id': final_id,
                'text_input_hash': text_hash, 'outcome': 'committed',
                'output_manifest_sha256': _digest(manifest_path)}, separators=(',', ':')))
            return 0
        raise LiveFinalizeError('FINAL_RUN_EXISTS')
    if run.exists() or output.exists():
        # A prior attempt did not publish a manifest. These paths contain only
        # derived text for this final_run_id; the capture journals are elsewhere.
        if run.exists():
            shutil.rmtree(run)
        if output.exists():
            shutil.rmtree(output)
    run.mkdir(parents=True, mode=0o700)
    segments, legacy, ref_map = [], [], {}
    for capture in frozen:
        for item in capture['entries']:
            if item['kind'] != 'final':
                continue
            for part in item['payload']['segments']:
                if not part['raw_asr_text'].strip():
                    continue
                segment_id = part['segment_id']
                ref = {'session_id': capture['session_id'], 'segment_id': segment_id}
                if any(s['session_id'] == ref['session_id'] and s['id'] == segment_id for s in segments):
                    raise LiveFinalizeError('JOURNAL_CORRUPT')
                internal_id = f'seg_{len(legacy)+1:04d}'
                ref_map[internal_id] = ref
                new = {'id': segment_id, 'session_id': capture['session_id'],
                       'capture_index': capture['capture_index'],
                       'canonical_sample_start': part['canonical_sample_start'],
                       'canonical_sample_end': part['canonical_sample_end'],
                       'start_ms': part['start_ms'], 'end_ms': part['end_ms'],
                       'raw_asr_text': part['raw_asr_text'], 'text': part['raw_asr_text'],
                       'speaker_ids': part['speaker_ids'], 'speaker_status': part['speaker_status'],
                       'speaker_revision': part.get('speaker_revision', 0), 'language': 'mixed',
                       'flags': part.get('flags', [])}
                segments.append(new)
                legacy.append({'id': internal_id, 'start_ms': part['start_ms'],
                               'end_ms': part['end_ms'], 'speaker_ids': part['speaker_ids'],
                               'speaker_status': part['speaker_status'], 'language': 'mixed',
                               'text': part['raw_asr_text'], 'flags': part.get('flags', [])})
    for capture in frozen:
        for item in capture['entries']:
            if item['kind'] != 'speaker_revision':
                continue
            payload = item['payload']
            matches = [index for index, segment in enumerate(segments) if
                       segment['session_id'] == capture['session_id'] and
                       segment['id'] == payload['segment_id']]
            if len(matches) != 1:
                raise LiveFinalizeError('JOURNAL_CORRUPT')
            index = matches[0]
            segment = segments[index]
            if (payload['previous_revision'] != segment['speaker_revision'] or
                payload['revision'] != segment['speaker_revision'] + 1):
                raise LiveFinalizeError('JOURNAL_CORRUPT')
            segment['speaker_revision'] = payload['revision']
            segment['speaker_ids'] = payload['speaker_ids']
            segment['speaker_status'] = payload['speaker_status']
            legacy[index]['speaker_ids'] = payload['speaker_ids']
            legacy[index]['speaker_status'] = payload['speaker_status']
    transcript = {'schema_version': '3.0' if archived else '2.0',
                  'source_kind': 'live_microphone', 'input_sha256': None,
                  'text_input_hash': text_hash, 'capture_sessions': [
                      {key: value for key, value in capture.items() if key != 'entries'} for capture in frozen],
                  'segments': segments}
    if archived:
        transcript.update(audio_policy='archived', audio_owner='timely_record_apps')
    else:
        transcript.update(audio_persisted=False, audio_available=False)
    _atomic_json(run / 'transcript.json', transcript)
    _atomic_json(run / 'readable_blocks.v2.json', {'schema_version': 'readable_blocks.v2',
        'blocks': [{'block_id': f'block_{index:04d}', 'source_refs': [ref_map[f'seg_{index:04d}']],
                    'capture_index': item['capture_index'], 'start_ms': item['start_ms'],
                    'end_ms': item['end_ms'], 'text': item['raw_asr_text'],
                    'speaker_ids': item['speaker_ids'], 'speaker_status': item['speaker_status']}
                   for index, item in enumerate(segments, 1)]})
    if legacy:
        _atomic_json(run / 'summary_input.json', {'schema_version': '1.0', 'input_sha256': text_hash,
            'duration_ms': sum(int(s['entries'][-1]['payload'].get('canonical_sample_end', 0) / 16)
                               for s in frozen if s['entries']), 'segments': legacy})
        # Existing summary stage consumes transcript.json; keep its legacy view
        # in a private text-only subdirectory, then discard that adapter output.
        summary_work = run / 'summary_work'
        summary_work.mkdir()
        shutil.copyfile(run / 'summary_input.json', summary_work / 'transcript.json')
        config = {'summary': 'llama_cpp_desktop', 'summary_window_chars': 4000,
                  'summary_max_tokens': 1200, 'summary_global_max_tokens': 1800}
        model = Path(runtime['model_root']) / 'summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
        if not model.is_file() or not Path(runtime['llama_path']).is_file():
            raise LiveFinalizeError('MODEL_NOT_READY')
        core.summary_stage(summary_work, config, {'summary_runtime': {'path': runtime['llama_path']},
            'summary': {'path': str(model)}}, request['summary_lang'],
            request.get('meeting_date'), request.get('timezone'))
        minutes = core.read(summary_work / 'minutes.json')
    else:
        minutes = core.empty_minutes(request['summary_lang'])
    for key, _ in SECTIONS:
        for claim in minutes.get(key, []):
            claim['segment_refs'] = [ref_map[id] for id in claim.pop('segment_ids', [])]
    minutes['source_kind'] = 'live_microphone'
    _atomic_json(run / 'minutes.json', minutes)
    documents = {
        'meeting_transcript.md': '# 逐段转写\n\n' + ''.join(
            ("上一采集段与本段之间未采集音频。\n\n" if capture['capture_index'] > 1 else '') +
            f"## 采集段 {capture['capture_index']}\n\n" + ''.join(
                f"- [{s['start_ms']/1000:.1f}–{s['end_ms']/1000:.1f} 秒] "
                f"{_speaker_label(s)}：{s['raw_asr_text']}\n"
                for s in segments if s['capture_index'] == capture['capture_index']) + '\n'
            for capture in frozen),
        'meeting_readable_transcript.md': '# 连续发言稿\n\n' + ''.join(
            ("上一采集段与本段之间未采集音频。\n\n" if capture['capture_index'] > 1 else '') +
            f"## 采集段 {capture['capture_index']}\n\n" + ''.join(
                f"**{_speaker_label(s)}**\n\n{s['raw_asr_text']}\n\n"
                for s in segments if s['capture_index'] == capture['capture_index'])
            for capture in frozen),
        'meeting_minutes.md': _render_minutes(minutes),
    }
    if not segments:
        for name in ('meeting_transcript.md', 'meeting_readable_transcript.md'):
            documents[name] += '\n本次录入没有可确认的语音文字。\n'
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging = output.parent / f'.{final_id}.staging'
    if staging.exists():
        raise LiveFinalizeError('FINAL_RUN_EXISTS')
    staging.mkdir(mode=0o700)
    try:
        for name, content in documents.items():
            with (staging / name).open('x', encoding='utf-8') as destination:
                destination.write(content)
                destination.flush(); os.fsync(destination.fileno())
        directory = os.open(staging, os.O_RDONLY)
        try: os.fsync(directory)
        finally: os.close(directory)
        staging.rename(output)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    hashes = {name: _digest(output / name) for name in DOCUMENTS}
    status = 'completed_no_speech' if not segments else 'completed_with_warnings' if has_gap or any(
        c['close_state'] == 'recovered_prefix' for c in frozen) or any(
        s['speaker_status'] != 'assigned' for s in segments) else 'completed'
    manifest = {'schema_version': '4.0' if archived else '3.0',
        'source_kind': 'live_microphone', 'job_id': job_id,
        'run_id': final_id, 'command_id': request['command_id'], 'text_input_hash': text_hash,
        'status': status,
        'input_sha256': None, 'output_dir': str(output), 'output_hashes': hashes,
        'artifact_hashes': {name: _digest(run / name) for name in
            ('transcript.json', 'minutes.json', 'readable_blocks.v2.json')},
        'manifest_revision': 1, 'finished_at': datetime.now(timezone.utc).isoformat()}
    if archived:
        manifest.update(audio_policy='archived', audio_owner='timely_record_apps',
                        audio_persisted_by_core=False)
    else:
        manifest.update(audio_persisted=False, audio_available=False)
    _atomic_json(manifest_path, manifest)
    print(json.dumps({'schema_version': 'live_task.finalize.result.v2' if archived else
        'live_task.finalize.result.v1', 'final_run_id': final_id,
        'text_input_hash': text_hash, 'outcome': 'committed',
        'output_manifest_sha256': _digest(manifest_path)}, separators=(',', ':')))
    return 0
