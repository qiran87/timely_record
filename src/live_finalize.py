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
from live_word_attribution import validate_span_edit
from live_readable_l37 import NoPreviewSpeaker
from live_readable_turns import build_readable_turns_v1, render_readable_turns_v1
from readable_transcript import display_text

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


def build_live_readable_blocks(segments, frozen, *, max_gap_ms=1500,
                               max_span_ms=30000, max_chars=300):
    """Group confirmed chunks for reading without changing their source text.

    Acoustic chunks stay in the journal and transcript. A logical reading
    block may cover several chunks only when one speaker and one capture are
    certain, their times are ordered, and no recorded gap lies between them.
    """
    blocks = []
    for capture in frozen:
        capture_index = capture['capture_index']
        gaps = [(entry['payload']['canonical_sample_start'],
                 entry['payload']['canonical_sample_end'])
                for entry in capture['entries'] if entry['kind'] == 'gap']
        for item in segments:
            if item['capture_index'] != capture_index:
                continue
            source_text = item.get('text', item['raw_asr_text'])
            previous = blocks[-1] if blocks and blocks[-1]['capture_index'] == capture_index else None
            source = {'session_id': item['session_id'], 'segment_id': item['id']}
            can_merge = (previous is not None and
                previous['speaker_status'] == item['speaker_status'] == 'assigned' and
                len(item['speaker_ids']) == 1 and
                previous['speaker_ids'] == item['speaker_ids'] and
                0 <= item['canonical_sample_start'] - previous['_last_sample_end'] <= max_gap_ms * 16 and
                item['end_ms'] - previous['start_ms'] <= max_span_ms and
                previous['_chars'] + len(source_text) <= max_chars and
                not any(a < item['canonical_sample_start'] and
                        b > previous['_last_sample_end'] for a, b in gaps))
            if can_merge:
                previous['end_ms'] = item['end_ms']
                previous['source_refs'].append(source)
                previous['_parts'].append({'text': source_text})
                previous['_last_sample_end'] = item['canonical_sample_end']
                previous['_chars'] += len(source_text)
            else:
                blocks.append({'block_id': f'block_{len(blocks) + 1:04d}',
                    'source_refs': [source], 'capture_index': capture_index,
                    'start_ms': item['start_ms'], 'end_ms': item['end_ms'],
                    'speaker_ids': item['speaker_ids'],
                    'speaker_status': item['speaker_status'],
                    '_parts': [{'text': source_text}],
                    '_last_sample_end': item['canonical_sample_end'],
                    '_chars': len(source_text)})
    for block in blocks:
        block['text'] = display_text(block.pop('_parts'))
        del block['_last_sample_end'], block['_chars']
    return blocks


def replay_span_revisions(segments, frozen):
    """Apply v3 span edits in journal order; never trust stale text offsets."""
    session_end = {c['session_id']: max((entry['payload'].get('canonical_sample_end', 0)
                   for entry in c['entries'] if entry['kind'] == 'stopped'), default=max(
                   (s['canonical_sample_end'] for s in segments if s['session_id'] == c['session_id']), default=0))
                   for c in frozen}
    state = {(s['session_id'], s['id']): {
        'segment_id': s['id'], 'text': s['raw_asr_text'], 'text_revision': 0,
        'speaker_revision': s['speaker_revision'], 'speaker_span_revision': 0,
        'canonical_sample_start': s['canonical_sample_start'],
        'canonical_sample_end': s['canonical_sample_end'],
        'session_sample_end': session_end[s['session_id']],
        'speaker_spans': None, 'span_invalidated': False}
        for s in segments}
    for capture in frozen:
        sid = capture['session_id']
        for entry in capture['entries']:
            kind, payload = entry['kind'], entry['payload']
            if kind == 'text_revision':
                for edit in payload['edits']:
                    target = state.get((sid, edit.get('segment_id')))
                    if target is None or edit.get('previous_revision') != target['text_revision'] or (
                            edit.get('before_sha256') != sha256(target['text'].encode()).hexdigest()):
                        raise LiveFinalizeError('JOURNAL_CORRUPT')
                    target['text'], target['text_revision'] = edit['text'], edit['revision']
                    if target['speaker_spans'] is not None:
                        target['speaker_spans'] = None
                        target['span_invalidated'] = True
            elif kind == 'speaker_revision':
                target = state.get((sid, payload.get('segment_id')))
                if target is None or target['speaker_span_revision'] or target['speaker_spans'] is not None:
                    raise LiveFinalizeError('JOURNAL_CORRUPT')
                target['speaker_revision'] = payload['revision']
            elif kind == 'speaker_span_revision':
                edits = payload.get('edits')
                if (capture['journal_version'] != 3 or
                        payload.get('schema_version') != 'live.speaker_span_revision.v1' or
                        not isinstance(edits, list) or not 1 <= len(edits) <= 2 or
                        len({edit.get('segment_id') for edit in edits}) != len(edits)):
                    raise LiveFinalizeError('JOURNAL_CORRUPT')
                targets = [state.get((sid, edit.get('segment_id'))) for edit in edits]
                if any(target is None for target in targets):
                    raise LiveFinalizeError('JOURNAL_CORRUPT')
                try:
                    for target, edit in zip(targets, edits):
                        validate_span_edit(target, edit)
                except ValueError as error:
                    raise LiveFinalizeError('JOURNAL_CORRUPT') from error
                for target, edit in zip(targets, edits):
                    target['speaker_spans'] = edit['spans']
                    target['speaker_span_revision'] = edit['revision']
                    target['span_invalidated'] = False
    for segment in segments:
        target = state[(segment['session_id'], segment['id'])]
        if segment['text'] != target['text'] or segment['text_revision'] != target['text_revision']:
            raise LiveFinalizeError('JOURNAL_CORRUPT')
        spans = target['speaker_spans']
        if spans is None:
            spans = [{'char_byte_start': 0,
                      'char_byte_end': len(segment['text'].encode('utf-8')),
                      'canonical_sample_start': segment['canonical_sample_start'],
                      'canonical_sample_end': segment['canonical_sample_end'],
                      'speaker_status': 'unknown' if target['span_invalidated'] else segment['speaker_status'],
                      'speaker_ids': [] if target['span_invalidated'] else segment['speaker_ids'],
                      'time_evidence': 'invalidated_text_revision' if target['span_invalidated'] else 'segment_only'}]
        segment['speaker_spans'] = spans
        segment['speaker_span_revision'] = target['speaker_span_revision']


def build_live_readable_blocks_v3(segments, frozen):
    """One ordered reference per source span; text appears exactly once."""
    blocks = []
    for segment in segments:
        encoded = segment['text'].encode('utf-8')
        for index, span in enumerate(segment['speaker_spans']):
            text = encoded[span['char_byte_start']:span['char_byte_end']].decode('utf-8')
            blocks.append({'block_id': f'block_{len(blocks)+1:04d}',
                           'source_refs': [{'session_id': segment['session_id'],
                                            'segment_id': segment['id'], 'span_index': index}],
                           'capture_index': segment['capture_index'],
                           'start_ms': span['canonical_sample_start'] // 16,
                           'end_ms': (span['canonical_sample_end'] + 15) // 16,
                           'speaker_status': span['speaker_status'],
                           'speaker_ids': span['speaker_ids'], 'text': text})
    return blocks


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
        version = spec.get('journal_version', 1)
        if version not in (1, 2, 3):
            raise LiveFinalizeError('LIVE_FINALIZE_REQUEST_INVALID')
        path = root / 'runs' / job_id / run_id / f'live_transcript.journal.v{version}.jsonl'
        if any(parent.is_symlink() for parent in (path, path.parent, path.parent.parent)):
            raise LiveFinalizeError('LIVE_PATH_INVALID')
        prefix = read_prefix(path)
        if ((version == 1 and any(entry['kind'] == 'text_revision' for entry in prefix['entries'])) or
                version < 3 and any(entry['kind'] == 'speaker_span_revision' for entry in prefix['entries'])):
            raise LiveFinalizeError('JOURNAL_CORRUPT')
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
                       'warning_codes': spec.get('warning_codes', []),
                       'journal_version': version})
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
    if 'speaker_change_before_text_split' in segment.get('flags', []):
        return '说话人切换 · 词语归属待核对'
    if segment['speaker_status'] == 'assigned' and segment['speaker_ids']:
        return f"第 {segment['capture_index']} 段 · " + '、'.join(segment['speaker_ids'])
    if segment['speaker_status'] == 'overlap':
        return '多人同时说话 · 待核对'
    return '说话人待核对'


def _visible_time_range(start_ms: int, end_ms: int) -> str:
    """Show finer precision only when tenths hide a real short word span."""
    for places in (1, 2, 3):
        start, end = f'{start_ms/1000:.{places}f}', f'{end_ms/1000:.{places}f}'
        if start != end or places == 3:
            return f'{start}–{end}'


def render_live_documents(transcript, readable_blocks, minutes, readable_turns=None):
    segments = transcript['segments']
    captures = transcript['capture_sessions']
    if transcript.get('schema_version') in ('2.1', '3.1'):
        visible = []
        for source in segments:
            encoded = source['text'].encode('utf-8')
            for span in source['speaker_spans']:
                visible.append({**source,
                    'start_ms': span['canonical_sample_start'] // 16,
                    'end_ms': (span['canonical_sample_end'] + 15) // 16,
                    'text': encoded[span['char_byte_start']:span['char_byte_end']].decode('utf-8'),
                    'speaker_status': span['speaker_status'], 'speaker_ids': span['speaker_ids'],
                    'flags': source['flags'] if span['time_evidence'] == 'segment_only' else []})
    else:
        visible = segments
    documents = {
        'meeting_transcript.md': '# 逐段转写\n\n' + ''.join(
            ("上一采集段与本段之间未采集音频。\n\n" if capture['capture_index'] > 1 else '') +
            f"## 采集段 {capture['capture_index']}\n\n" + ''.join(
                f"- [{_visible_time_range(s['start_ms'], s['end_ms'])} 秒] "
                f"{_speaker_label(s)}：{s['text']}\n"
                for s in visible if s['capture_index'] == capture['capture_index']) + '\n'
            for capture in captures),
        'meeting_readable_transcript.md': '# 连续发言稿\n\n' + ''.join(
            ("上一采集段与本段之间未采集音频。\n\n" if capture['capture_index'] > 1 else '') +
            f"## 采集段 {capture['capture_index']}\n\n" + ''.join(
                f"**{_speaker_label(block)}**\n\n{block['text']}\n\n"
                for block in readable_blocks if block['capture_index'] == capture['capture_index'])
            for capture in captures),
        'meeting_minutes.md': _render_minutes(minutes),
    }
    if readable_turns is not None:
        documents['meeting_readable_transcript.md'] = render_readable_turns_v1(readable_turns)
    if not segments:
        for name in ('meeting_transcript.md', 'meeting_readable_transcript.md'):
            documents[name] += '\n本次录入没有可确认的语音文字。\n'
    return documents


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
    span_contract = any(capture['journal_version'] == 3 for capture in frozen)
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
                       'text_revision': 0,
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
            if item['kind'] != 'text_revision':
                continue
            payload = item['payload']
            edits = payload.get('edits')
            if (payload.get('schema_version') != 'live.text_revision.v1' or
                    not isinstance(edits, list) or not 1 <= len(edits) <= 2):
                raise LiveFinalizeError('JOURNAL_CORRUPT')
            indexes = []
            for edit in edits:
                matches = [i for i, segment in enumerate(segments) if
                    segment['session_id'] == capture['session_id'] and segment['id'] == edit.get('segment_id')]
                if len(matches) != 1:
                    raise LiveFinalizeError('JOURNAL_CORRUPT')
                index = matches[0]
                segment = segments[index]
                if (edit.get('previous_revision') != segment['text_revision'] or
                        edit.get('revision') != segment['text_revision'] + 1 or
                        edit.get('before_sha256') != sha256(segment['text'].encode('utf-8')).hexdigest() or
                        not isinstance(edit.get('text'), str) or not edit['text'].strip()):
                    raise LiveFinalizeError('JOURNAL_CORRUPT')
                indexes.append(index)
            if len(set(indexes)) != len(indexes):
                raise LiveFinalizeError('JOURNAL_CORRUPT')
            for index, edit in zip(indexes, edits):
                segments[index]['text'] = edit['text']
                segments[index]['text_revision'] = edit['revision']
                legacy[index]['text'] = edit['text']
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
    if span_contract:
        replay_span_revisions(segments, frozen)
        # The summary adapter still accepts one source segment at a time. A
        # source containing different speaker spans has no truthful single
        # owner, even if its original ASR final carried a segment-wide label.
        for segment, summary_segment in zip(segments, legacy):
            labels = {(span['speaker_status'], tuple(span['speaker_ids']))
                      for span in segment['speaker_spans']}
            if len(labels) == 1:
                status, ids = next(iter(labels))
                summary_segment['speaker_status'] = status
                summary_segment['speaker_ids'] = list(ids)
            else:
                summary_segment['speaker_status'] = 'unknown'
                summary_segment['speaker_ids'] = []
                summary_segment['flags'] = [*summary_segment['flags'],
                                            'speaker_mixed_span']
    transcript = {'schema_version': ('3.1' if archived else '2.1') if span_contract else
                  ('3.0' if archived else '2.0'),
                  'source_kind': 'live_microphone', 'input_sha256': None,
                  'text_input_hash': text_hash, 'capture_sessions': [
                      {key: value for key, value in capture.items() if key != 'entries'} for capture in frozen],
                  'segments': segments}
    if archived:
        transcript.update(audio_policy='archived', audio_owner='timely_record_apps')
    else:
        transcript.update(audio_persisted=False, audio_available=False)
    _atomic_json(run / 'transcript.json', transcript)
    readable_version = 3 if span_contract else 2
    readable_blocks = (build_live_readable_blocks_v3(segments, frozen) if span_contract else
                       build_live_readable_blocks(segments, frozen))
    _atomic_json(run / f'readable_blocks.v{readable_version}.json', {'schema_version': f'readable_blocks.v{readable_version}',
        'blocks': readable_blocks})
    readable_turns = None
    readable_fallback = None
    if span_contract and segments:
        try:
            readable_turns = build_readable_turns_v1(transcript, readable_blocks)
        except NoPreviewSpeaker:
            readable_fallback = 'no_source_speaker_anchor'
        except ValueError as exc:
            raise LiveFinalizeError('JOURNAL_CORRUPT') from exc
        if readable_turns is not None:
            _atomic_json(run / 'readable_turns.v1.json', readable_turns)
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
                  'summary_max_tokens': 1800, 'summary_max_items_per_section': 8,
                  'summary_text_chars': 100, 'summary_skip_global_merge': True,
                  'summary_checkpoint_dir': str(root / 'runs' / job_id / 'summary_checkpoint')}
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
    documents = render_live_documents(transcript, readable_blocks, minutes, readable_turns)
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
    has_unknown_span = any(span['speaker_status'] != 'assigned' for segment in segments
                           for span in segment.get('speaker_spans', [])) if span_contract else False
    status = 'completed_no_speech' if not segments else 'completed_with_warnings' if has_gap or has_unknown_span or any(
        c['close_state'] == 'recovered_prefix' for c in frozen) or any(
        s['speaker_status'] != 'assigned' for s in segments) else 'completed'
    manifest = {'schema_version': ('4.2' if archived else '3.2') if readable_turns is not None else
                ('4.1' if archived else '3.1') if span_contract else
                ('4.0' if archived else '3.0'),
        'source_kind': 'live_microphone', 'job_id': job_id,
        'run_id': final_id, 'command_id': request['command_id'], 'text_input_hash': text_hash,
        'status': status,
        'input_sha256': None, 'output_dir': str(output), 'output_hashes': hashes,
        'artifact_hashes': {name: _digest(run / name) for name in
            ('transcript.json', 'minutes.json', f'readable_blocks.v{readable_version}.json',
             *(['readable_turns.v1.json'] if readable_turns is not None else []))},
        'manifest_revision': 1, 'finished_at': datetime.now(timezone.utc).isoformat()}
    if span_contract:
        manifest['readable_projection'] = ('readable_turns.v1' if readable_turns is not None
                                           else readable_fallback or 'no_speech')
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
