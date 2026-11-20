"""Acoustic word-time attribution with exact UTF-8 source-text conservation.

Forced alignment supplies times only. A speaker label requires independent,
complete acoustic activity over that time; ambiguous tokens remain unknown.
"""
from __future__ import annotations

from hashlib import sha256
import unicodedata


def _substantive(character: str) -> bool:
    return unicodedata.category(character)[0] not in ('P', 'S', 'Z', 'C')


def align_text_bytes(text: str, tokens: list[dict]) -> list[dict]:
    """Map ordered aligner tokens to every byte of the unchanged source text.

    Inter-token punctuation belongs to the preceding token; leading marks
    belong to the first token. Any lexical mismatch abstains completely.
    """
    if not text or not tokens:
        raise ValueError('ALIGNMENT_UNRELIABLE')
    significant = [(i, c) for i, c in enumerate(text) if _substantive(c)]
    normalized = ''.join(c for _, c in significant)
    token_texts = [''.join(c for c in token['text'] if _substantive(c)) for token in tokens]
    if not normalized or any(not value for value in token_texts) or ''.join(token_texts) != normalized:
        raise ValueError('ALIGNMENT_UNRELIABLE')
    offsets = [0]
    for char in text:
        offsets.append(offsets[-1] + len(char.encode('utf-8')))
    mapped, next_sig, left = [], 0, 0
    for index, (token, value) in enumerate(zip(tokens, token_texts)):
        next_sig += len(value)
        right = (significant[next_sig][0] if next_sig < len(significant) else len(text))
        if right <= left:
            raise ValueError('ALIGNMENT_UNRELIABLE')
        start, end = token['sample_start'], token['sample_end']
        if (not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start or
                index and start < tokens[index - 1]['sample_start']):
            raise ValueError('ALIGNMENT_UNRELIABLE')
        mapped.append({'char_byte_start': offsets[left], 'char_byte_end': offsets[right],
                       'canonical_sample_start': start, 'canonical_sample_end': end})
        left = right
    if mapped[-1]['char_byte_end'] != offsets[-1]:
        raise ValueError('ALIGNMENT_UNRELIABLE')
    return mapped


def _bridged_speaker(start: int, end: int, runs: list[dict], *,
                     max_gap: int, min_support: int, min_fraction: float) -> str | None:
    """Use strong same-speaker flanks to rescue one token crossing a short gap.

    The token must itself overlap supported speech. A gap with overlap, a
    competing speaker, or insufficient flanking speech remains unknown.
    """
    if end <= start or not runs:
        return None
    ordered = sorted(runs, key=lambda run: run['sample_start'])
    merged = []
    for run in ordered:
        if (merged and run['speaker_status'] == 'assigned' and
                merged[-1]['speaker_status'] == 'assigned' and
                run['speaker_ids'] == merged[-1]['speaker_ids'] and
                run['sample_start'] == merged[-1]['sample_end']):
            merged[-1]['sample_end'] = run['sample_end']
        else:
            merged.append(dict(run))
    support = {}
    for run in merged:
        length = max(0, min(end, run['sample_end']) - max(start, run['sample_start']))
        if not length:
            continue
        if run['speaker_status'] == 'overlap':
            return None
        if run['speaker_status'] == 'assigned' and run.get('evidence_complete'):
            speaker = run['speaker_ids'][0]
            support[speaker] = support.get(speaker, 0) + length
    if len(support) != 1:
        return None
    speaker, amount = next(iter(support.items()))
    if amount < min_support or amount < (end-start) * min_fraction:
        return None
    assigned = [run for run in merged if run['speaker_status'] == 'assigned']
    for left, right in zip(assigned, assigned[1:]):
        if (left['speaker_status'] != 'assigned' or left['speaker_ids'] != [speaker] or
                right['speaker_status'] != 'assigned' or right['speaker_ids'] != [speaker] or
                left['sample_end'] > end or right['sample_start'] < start or
                right['sample_start'] - left['sample_end'] > max_gap or
                left['sample_end'] - left['sample_start'] < min_support or
                right['sample_end'] - right['sample_start'] < min_support):
            continue
        gap = [run for run in merged if left['sample_end'] <= run['sample_start'] and
               run['sample_end'] <= right['sample_start']]
        if gap and all(run['speaker_status'] == 'unknown' for run in gap):
            return speaker
    return None


def attribute_words(text: str, tokens: list[dict], runs: list[dict],
                    *, coverage_threshold: float = .80,
                    minimum_ms: int = 80, merge: bool = True,
                    turn_boundaries: tuple[int, ...] = (),
                    boundary_guard_ms: int = 0,
                    group_short_asr_tokens: bool = False,
                    source_byte_boundaries: tuple[int, ...] = (),
                    same_speaker_bridge_ms: int = 0) -> list[dict]:
    """Return full-cover subspans, or raise to leave the source unchanged."""
    if group_short_asr_tokens:
        # SenseVoice supplies character onsets. A 60 ms subword is too short
        # for independent attribution; join it to the next acoustic unit only
        # inside one source and before punctuation or a real audio gap. The
        # resulting unit must still pass the same 80% acoustic coverage gate.
        original = align_text_bytes(text, tokens)
        encoded = text.encode('utf-8')
        grouped_tokens = []
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if index + 1 < len(tokens):
                following = tokens[index + 1]
                a, b = token['sample_start'], token['sample_end']
                gap = following['sample_start'] - b
                chars = encoded[original[index]['char_byte_start']:
                                original[index]['char_byte_end']].decode('utf-8')
                if (0 < b-a < minimum_ms*16 and 0 <= gap <= minimum_ms*16 and
                        following['sample_end'] - a <= 300*16 and
                        original[index]['char_byte_end'] not in source_byte_boundaries and
                        not any(unicodedata.category(char)[0] == 'P' for char in chars)):
                    grouped_tokens.append({'text': token['text'] + following['text'],
                        'sample_start': a, 'sample_end': following['sample_end']})
                    index += 2
                    continue
            grouped_tokens.append(token)
            index += 1
        tokens = grouped_tokens
    mapped = align_text_bytes(text, tokens)
    result = []
    for token in mapped:
        start, end = token['canonical_sample_start'], token['canonical_sample_end']
        duration = end - start
        covered = {}
        total = 0
        overlap = 0
        for run in runs:
            length = max(0, min(end, run['sample_end']) - max(start, run['sample_start']))
            if not length:
                continue
            total += length
            status, ids = run['speaker_status'], run['speaker_ids']
            if status == 'overlap':
                overlap += length
            elif status == 'assigned' and len(ids) == 1 and run.get('evidence_complete'):
                covered[ids[0]] = covered.get(ids[0], 0) + length
        status, ids = 'unknown', []
        if duration >= minimum_ms * 16 and total >= duration * .95:
            if overlap >= duration * coverage_threshold:
                status = 'overlap'
            elif covered:
                winner, amount = max(covered.items(), key=lambda item: item[1])
                if amount >= duration * coverage_threshold and amount > duration - amount:
                    status, ids = 'assigned', [winner]
        bridged = False
        if status == 'unknown' and same_speaker_bridge_ms > 0 and total >= duration * .95:
            speaker = _bridged_speaker(start, end, runs,
                max_gap=same_speaker_bridge_ms * 16,
                min_support=160 * 16, min_fraction=.55)
            if speaker and not any(abs(boundary - start) <= boundary_guard_ms * 16 or
                                   abs(boundary - end) <= boundary_guard_ms * 16
                                   for boundary in turn_boundaries):
                status, ids, bridged = 'assigned', [speaker], True
        if (status == 'assigned' and boundary_guard_ms > 0 and any(
                boundary-boundary_guard_ms*16 <= end <= boundary
                for boundary in turn_boundaries)):
            status, ids = 'unknown', []
        result.append({**token, 'speaker_status': status, 'speaker_ids': ids,
                       'time_evidence': ('bridged_acoustic' if bridged and status == 'assigned' else
                                         'aligned_acoustic' if status != 'unknown' else 'abstained')})
    if not merge:
        return result
    # Adjacent labels may be grouped for display, but no text byte may vanish.
    grouped = []
    for value in result:
        if (grouped and grouped[-1]['char_byte_end'] == value['char_byte_start'] and
                grouped[-1]['speaker_status'] == value['speaker_status'] and
                grouped[-1]['speaker_ids'] == value['speaker_ids'] and
                grouped[-1]['time_evidence'] == value['time_evidence']):
            grouped[-1]['char_byte_end'] = value['char_byte_end']
            grouped[-1]['canonical_sample_end'] = value['canonical_sample_end']
        else:
            grouped.append(value.copy())
    return grouped


def split_source_spans(segments: list[dict], attributed: list[dict]) -> list[list[dict]]:
    """Project a jointly aligned text window back onto its original sources."""
    result = []
    offset = 0
    for segment in segments:
        length = len(segment['text'].encode('utf-8'))
        pieces = []
        for span in attributed:
            a = max(offset, span['char_byte_start'])
            b = min(offset + length, span['char_byte_end'])
            if a >= b:
                continue
            part = {**span, 'char_byte_start': a-offset, 'char_byte_end': b-offset}
            if a != span['char_byte_start'] or b != span['char_byte_end']:
                part['speaker_status'], part['speaker_ids'] = 'unknown', []
                part['time_evidence'] = 'cross_source_token'
            pieces.append(part)
        if not pieces or pieces[0]['char_byte_start'] != 0 or pieces[-1]['char_byte_end'] != length:
            raise ValueError('ALIGNMENT_UNRELIABLE')
        grouped = []
        for part in pieces:
            if (grouped and grouped[-1]['char_byte_end'] == part['char_byte_start'] and
                    grouped[-1]['canonical_sample_end'] <= part['canonical_sample_start'] and
                    all(grouped[-1][key] == part[key] for key in
                        ('speaker_status', 'speaker_ids', 'time_evidence'))):
                grouped[-1]['char_byte_end'] = part['char_byte_end']
                grouped[-1]['canonical_sample_end'] = part['canonical_sample_end']
            else:
                grouped.append(part.copy())
        result.append(grouped)
        offset += length
    if not attributed or attributed[-1]['char_byte_end'] != offset:
        raise ValueError('ALIGNMENT_UNRELIABLE')
    return result


def rebase_edge_spans(old_text: str, new_text: str, old_spans: list[dict],
                      sample_start: int, sample_end: int) -> list[dict] | None:
    """Carry unchanged edge text after a late revision; new text stays unknown.

    A middle replacement can reuse the same aggregated acoustic span on both
    sides, so it abstains. No old byte offset is ever interpreted as a new one.
    """
    if not old_text or not new_text or not old_spans or old_text == new_text:
        return None
    old_bytes, new_bytes = old_text.encode('utf-8'), new_text.encode('utf-8')
    if new_text.startswith(old_text):
        # Append only.
        carried = [span.copy() for span in old_spans]
        carried.append({**old_spans[-1], 'char_byte_start': len(old_bytes),
            'char_byte_end': len(new_bytes),
            'canonical_sample_start': max(sample_start, min(sample_end,
                                                old_spans[-1]['canonical_sample_end'])),
            'canonical_sample_end': sample_end,
            'speaker_status': 'unknown', 'speaker_ids': [], 'time_evidence': 'abstained'})
        return carried
    if new_text.endswith(old_text):
        # Prepend only.
        shift = len(new_bytes) - len(old_bytes)
        first = old_spans[0]['canonical_sample_start']
        unknown = {**old_spans[0], 'char_byte_start': 0, 'char_byte_end': shift,
            'canonical_sample_start': sample_start,
            'canonical_sample_end': max(sample_start, first),
            'speaker_status': 'unknown', 'speaker_ids': [], 'time_evidence': 'abstained'}
        return [unknown] + [{**span, 'char_byte_start': span['char_byte_start'] + shift,
                             'char_byte_end': span['char_byte_end'] + shift}
                            for span in old_spans]
    if old_text.startswith(new_text):
        # Only punctuation deletion preserves the retained token timing.
        if any(_substantive(char) for char in old_text[len(new_text):]):
            return None
        limit = len(new_bytes)
        return [{**span, 'char_byte_end': min(span['char_byte_end'], limit)}
                for span in old_spans if span['char_byte_start'] < limit]
    if old_text.endswith(new_text):
        if any(_substantive(char) for char in old_text[:-len(new_text)]):
            return None
        offset = len(old_bytes) - len(new_bytes)
        return [{**span, 'char_byte_start': max(span['char_byte_start'], offset) - offset,
                 'char_byte_end': span['char_byte_end'] - offset}
                for span in old_spans if span['char_byte_end'] > offset]
    return None


def recover_rebased_edge_acoustic(old_text: str, new_text: str, spans: list[dict],
                                  runs: list[dict], *, minimum_ms: int = 80,
                                  maximum_ms: int = 400) -> tuple[list[dict], bool]:
    """Label a late edge insertion only inside a verified acoustic time gap.

    Adjacent text or matching speaker labels alone are not evidence. The new
    text must fit a short, otherwise unused interval next to an unchanged,
    acoustically aligned word; the interval itself must contain one speaker
    and no competing or overlapping activity.
    """
    if not old_text or not new_text or len(spans) < 2 or not runs:
        return spans, False
    if new_text.startswith(old_text) and new_text.endswith(old_text):
        # Repeated text can represent either an append or a prepend.
        return spans, False
    if new_text.endswith(old_text):
        inserted, index, neighbor = new_text[:-len(old_text)], 0, spans[1]
    elif new_text.startswith(old_text):
        inserted, index, neighbor = new_text[len(old_text):], -1, spans[-2]
    else:
        return spans, False
    lexical = [char for char in inserted if _substantive(char)]
    if not 1 <= len(lexical) <= 2:
        return spans, False
    edge = spans[index]
    encoded = new_text.encode('utf-8')
    if (encoded[edge['char_byte_start']:edge['char_byte_end']] != inserted.encode('utf-8') or
            edge['speaker_status'] != 'unknown' or
            neighbor['speaker_status'] != 'assigned' or
            neighbor['time_evidence'] != 'aligned_acoustic'):
        return spans, False
    start, end = edge['canonical_sample_start'], edge['canonical_sample_end']
    duration = end - start
    if (not minimum_ms * 16 <= duration <= maximum_ms * 16 or
            (index == 0 and end > neighbor['canonical_sample_start']) or
            (index == -1 and start < neighbor['canonical_sample_end'])):
        return spans, False
    speaker = neighbor['speaker_ids'][0]
    covered = support = 0
    for run in runs:
        width = max(0, min(end, run['sample_end']) - max(start, run['sample_start']))
        if not width:
            continue
        covered += width
        if (run['speaker_status'] == 'overlap' or
                run['speaker_status'] == 'assigned' and
                (run['speaker_ids'] != [speaker] or not run.get('evidence_complete'))):
            return spans, False
        if run['speaker_status'] == 'assigned':
            support += width
    if covered < duration * .95 or covered > duration * 1.05 or support < duration * .80:
        return spans, False
    updated = [span.copy() for span in spans]
    updated[index].update(speaker_status='assigned', speaker_ids=[speaker],
                          time_evidence='bridged_acoustic')
    return updated, True


def is_monotonic_speaker_refinement(old: list[dict], new: list[dict]) -> bool:
    """A later frame may resolve unknown bytes, never rewrite known owners."""
    improved = False
    for left in old:
        for right in new:
            width = min(left['char_byte_end'], right['char_byte_end']) - max(
                left['char_byte_start'], right['char_byte_start'])
            if width <= 0:
                continue
            if left['speaker_status'] != 'unknown':
                if (left['speaker_status'] != right['speaker_status'] or
                        left['speaker_ids'] != right['speaker_ids']):
                    return False
            elif right['speaker_status'] != 'unknown':
                improved = True
    return improved


def validate_span_edit(segment: dict, edit: dict) -> None:
    """Validate a journal edit before any projection or replay applies it."""
    text = segment['text']
    if (edit.get('segment_id') != segment['segment_id'] or
            edit.get('base_text_revision') != segment['text_revision'] or
            edit.get('base_text_sha256') != sha256(text.encode('utf-8')).hexdigest() or
            edit.get('previous_revision') != segment.get('speaker_span_revision', 0) or
            edit.get('revision') != segment.get('speaker_span_revision', 0) + 1):
        raise ValueError('SPAN_REVISION_CONFLICT')
    spans = edit.get('spans')
    if not isinstance(spans, list) or not 1 <= len(spans) <= 256:
        raise ValueError('SPAN_REVISION_INVALID')
    cursor = 0
    previous_sample = 0
    session_end = segment.get('session_sample_end')
    for value in spans:
        a, b = value.get('char_byte_start'), value.get('char_byte_end')
        sample_a, sample_b = value.get('canonical_sample_start'), value.get('canonical_sample_end')
        status, ids = value.get('speaker_status'), value.get('speaker_ids')
        if (set(value) != {'char_byte_start', 'char_byte_end', 'canonical_sample_start',
                           'canonical_sample_end', 'speaker_status', 'speaker_ids', 'time_evidence'} or
                value['time_evidence'] not in ('aligned_acoustic', 'bridged_acoustic',
                                              'abstained', 'cross_source_token') or
                not all(isinstance(x, int) and not isinstance(x, bool) for x in (a, b, sample_a, sample_b)) or
                a != cursor or b <= a or not 0 <= sample_a <= sample_b or
                sample_a < previous_sample or
                (session_end is not None and sample_b > session_end) or
                status not in ('assigned', 'unknown', 'overlap') or
                not isinstance(ids, list) or
                any(not isinstance(speaker, str) or not speaker.startswith('speaker_') for speaker in ids) or
                (status == 'assigned' and len(ids) != 1) or
                (status != 'assigned' and ids)):
            raise ValueError('SPAN_REVISION_INVALID')
        cursor = b
        previous_sample = sample_b
    if cursor != len(text.encode('utf-8')):
        raise ValueError('SPAN_REVISION_INVALID')
    # Reject splits inside a UTF-8 code point and malformed encoding changes.
    encoded = text.encode('utf-8')
    try:
        for value in spans:
            encoded[value['char_byte_start']:value['char_byte_end']].decode('utf-8')
    except UnicodeDecodeError as error:
        raise ValueError('SPAN_REVISION_INVALID') from error
