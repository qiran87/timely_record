"""Audio-backed, bounded single-character corrections for mixed-speaker ASR.

Two independently cut secondary ASR windows must agree on a uniquely anchored
character. The original timed word must be in clean, confirmed speech; words
inside overlap and changes to negation or numbers remain untouched.
"""
from __future__ import annotations

from live_word_attribution import align_text_bytes


_NEGATION = set('不没无未非否')


def _han(char: str) -> bool:
    return len(char) == 1 and ('\u3400' <= char <= '\u9fff')


def _unique_candidate(left: str, right: str, decoded: str) -> str | None:
    found = []
    for index in range(len(decoded)-4):
        if decoded[index:index+2] == left and decoded[index+3:index+5] == right:
            found.append(decoded[index+2])
    return found[0] if len(found) == 1 else None


def propose_clean_word_substitutions(text: str, tokens: list[dict], runs: list[dict],
                                     full_decode: str, focus_decode: str,
                                     *, max_edits: int = 2) -> tuple[str, list[dict], list[dict]]:
    """Return revised text/tokens and byte-level audit, or unchanged inputs."""
    if not text or not full_decode or not focus_decode:
        return text, tokens, []
    try:
        mapped = align_text_bytes(text, tokens)
    except ValueError:
        return text, tokens, []
    offsets = [0]
    for char in text:
        offsets.append(offsets[-1] + len(char.encode('utf-8')))
    revised = list(text)
    revised_tokens = [token.copy() for token in tokens]
    edits = []
    for i in range(2, len(text)-2):
        original = text[i]
        if not _han(original) or original in _NEGATION:
            continue
        left, right = text[i-2:i], text[i+1:i+3]
        if not all(_han(char) for char in left+right):
            continue
        source_pattern = left + original + right
        if text.count(source_pattern) != 1:
            continue
        first = _unique_candidate(left, right, full_decode)
        second = _unique_candidate(left, right, focus_decode)
        if first is None or first != second or first == original or not _han(first) or first in _NEGATION:
            continue
        owners = [j for j, token in enumerate(mapped)
                  if token['char_byte_start'] == offsets[i] and
                  token['char_byte_end'] == offsets[i+1]]
        if len(owners) != 1 or revised_tokens[owners[0]]['text'] != original:
            continue
        token = revised_tokens[owners[0]]
        start, end = token['sample_start'], token['sample_end']
        if end <= start:
            continue
        duration = end-start
        clean = {}
        overlap = 0
        for run in runs:
            width = max(0, min(end, run['sample_end'])-max(start, run['sample_start']))
            if run['speaker_status'] == 'overlap':
                overlap += width
            elif (run['speaker_status'] == 'assigned' and
                  run.get('evidence_complete') and len(run['speaker_ids']) == 1):
                owner = run['speaker_ids'][0]
                clean[owner] = clean.get(owner, 0) + width
        if overlap or max(clean.values(), default=0) < .8*duration:
            continue
        if any(run['speaker_status'] == 'overlap' and
               run['sample_start'] < end+300*16 and run['sample_end'] > start-300*16
               for run in runs):
            continue
        revised[i] = first
        token['text'] = first
        edits.append({'char_index': i, 'before': original, 'after': first,
                      'start_ms': start//16, 'end_ms': end//16,
                      'speaker_id': max(clean, key=clean.get)})
        if len(edits) >= max_edits:
            break
    candidate = ''.join(revised)
    try:
        align_text_bytes(candidate, revised_tokens)
    except ValueError:
        return text, tokens, []
    return candidate, revised_tokens, edits
