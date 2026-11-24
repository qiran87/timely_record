"""Bounded, source-preserving review of a weak turn confirmed in the next source.

The source ASR's punctuation and token onsets locate a possible boundary; they
never identify a person. Posterior evidence must support the new voice throughout
the tail, and a later clean anchor must confirm its channel independently.
"""
from __future__ import annotations

from live_word_attribution import align_text_bytes


_SENTENCE_END = frozenset('。？！?!；;')


def _speaker_index(value: str, width: int) -> int | None:
    if not isinstance(value, str) or not value.startswith('speaker_'):
        return None
    suffix = value[len('speaker_'):]
    if not suffix.isdecimal():
        return None
    result = int(suffix) - 1
    return result if 0 <= result < width else None


def _longest_true(values: list[bool]) -> int:
    longest = current = 0
    for value in values:
        current = current + 1 if value else 0
        longest = max(longest, current)
    return longest


def propose_successor_tail_spans(
    text: str, tokens: list[dict], frames: list[tuple[int, tuple[float, ...]]],
    frame_seconds: float, source_start: int, source_end: int,
    successor_end: int, old_speaker: str, new_speaker: str,
    missing_ranges: tuple[tuple[int, int], ...] = (),
) -> list[dict] | None:
    """Return two full-cover spans only when one internal turn is corroborated.

    The caller requires adjacent sources with different, already confirmed
    source-level speakers and no existing word-level ownership in the prior
    source. Missing frames or competing channel evidence cause abstention.
    """
    if (not text or not tokens or not frames or not 0 <= source_start < source_end < successor_end or
            old_speaker == new_speaker or not 0 < frame_seconds <= .1):
        return None
    if any(a < min(successor_end, source_end + 1200 * 16) and b > source_start
           for a, b in missing_ranges):
        return None
    width = len(frames[0][1])
    old_i = _speaker_index(old_speaker, width)
    new_i = _speaker_index(new_speaker, width)
    if old_i is None or new_i is None or any(len(p) != width for _, p in frames):
        return None
    try:
        mapped = align_text_bytes(text, tokens)
    except ValueError:
        return None
    if (tokens[0]['sample_start'] < source_start or
            tokens[-1]['sample_end'] > source_end):
        return None
    encoded = text.encode('utf-8')
    step = round(frame_seconds * 16000)
    indexed = [(round(index * frame_seconds * 16000), p) for index, p in frames]
    candidates = []
    for i, left in enumerate(mapped[:-1]):
        fragment = encoded[left['char_byte_start']:left['char_byte_end']].decode('utf-8')
        if not fragment.rstrip() or fragment.rstrip()[-1] not in _SENTENCE_END:
            continue
        boundary = tokens[i+1]['sample_start']
        if (boundary - source_start < 1000 * 16 or
                source_end - boundary < 1200 * 16 or
                boundary < tokens[i]['sample_end'] or
                tokens[i+1]['sample_end'] <= boundary):
            continue
        prior = [p for sample, p in indexed
                 if max(source_start, boundary - 4 * 16000) <= sample < boundary]
        tail = [p for sample, p in indexed if boundary <= sample < source_end]
        future = [p for sample, p in indexed
                  if source_end <= sample < min(successor_end, source_end + 1200 * 16)]
        if (not prior or not tail or not future or
                len(tail) * step < .90 * (source_end-boundary)):
            continue
        def margin(p, owner):
            return p[owner] - max(value for j, value in enumerate(p) if j != owner)
        old_clear = [p[old_i] >= .55 and margin(p, old_i) >= .20 for p in prior]
        new_clear = [p[new_i] >= .55 and margin(p, new_i) >= .20 for p in future]
        if (_longest_true(old_clear) * step < 400 * 16 or
                _longest_true(new_clear) * step < 400 * 16):
            continue
        if (sum(p[new_i] > max(v for j, v in enumerate(p) if j != new_i)
                for p in tail) < .90 * len(tail) or
                sum(p[new_i] >= .35 for p in tail) < .80 * len(tail) or
                sum(p[old_i] < .35 for p in tail) < .90 * len(tail) or
                sum(margin(p, new_i) for p in tail) / len(tail) < .12 or
                any(p[j] >= .55 and j != new_i
                    for p in tail for j in range(width))):
            continue
        byte_boundary = mapped[i+1]['char_byte_start']
        candidates.append([
            {'char_byte_start': 0, 'char_byte_end': byte_boundary,
             'canonical_sample_start': source_start, 'canonical_sample_end': boundary,
             'speaker_status': 'assigned', 'speaker_ids': [old_speaker],
             'time_evidence': 'aligned_acoustic'},
            {'char_byte_start': byte_boundary, 'char_byte_end': len(encoded),
             'canonical_sample_start': boundary, 'canonical_sample_end': source_end,
             'speaker_status': 'assigned', 'speaker_ids': [new_speaker],
             'time_evidence': 'bridged_acoustic'},
        ])
    return candidates[0] if len(candidates) == 1 else None
