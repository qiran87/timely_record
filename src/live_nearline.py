"""Bounded, speech-backed corrections while a live capture is still open.

Candidate generation is deliberately separate from publication.  A second ASR
observation proposes a small span; the local language model may choose only
among speech-compatible alternatives, or abstain.  No meeting vocabulary is
embedded here.
"""
from __future__ import annotations

from difflib import SequenceMatcher
from hashlib import sha256
import unicodedata

from boundary_lexical import LexicalRanker, comparable, phonetic_distance
from live_boundary_review import local_candidates


def text_hash(value: str) -> str:
    return sha256(value.encode('utf-8')).hexdigest()


def _han(value: str) -> bool:
    return bool(value) and all('CJK UNIFIED IDEOGRAPH' in unicodedata.name(c, '') for c in value)


def intra_candidates(segment: dict, alternative: str, ranker: LexicalRanker) -> list[dict]:
    """Find uniquely placed short substitutions in independent ASR hypotheses."""
    original = segment['raw_asr_text']
    source, heard = comparable(original), comparable(alternative)
    if not source or not heard or source == heard:
        return []
    result = []
    for tag, a, b, c, d in SequenceMatcher(None, source, heard, autojunk=False).get_opcodes():
        old, new = source[a:b], heard[c:d]
        left_match = (source[max(0,a-2):a] == heard[max(0,c-2):c]) if a >= 2 and c >= 2 else False
        right_match = source[b:b+2] == heard[d:d+2] if len(source)-b >= 2 and len(heard)-d >= 2 else False
        short_left = source[a-1:a] == heard[c-1:c] if a and c else False
        short_right = source[b:b+1] == heard[d:d+1] if b < len(source) and d < len(heard) else False
        if (tag != 'replace' or not 1 <= len(old) == len(new) <= 4 or
                not _han(old) or not _han(new) or phonetic_distance(old, new) > 0.45 or
                not ((left_match and short_right) or (short_left and right_match)) or
                original.count(old) != 1):
            continue
        if ranker is not None and (ranker.text_score(source[max(0, a-12):a], new, source[b:b+12]) -
                                   ranker.text_score(source[max(0, a-12):a], old, source[b:b+12]) < 2):
            continue
        if len(old) == 1:
            ranked = [{'text': value, 'phonetic_cost': 0.0 if value == new else
                phonetic_distance(value, new), 'source': 'independent_asr'}
                for value in (old, new)]
        else:
            ranked = ranker.rank([old, new], source[max(0, a-12):a], source[b:b+12])
            ranked = [item for item in ranked if phonetic_distance(item['text'], old) <= 0.45
                      and phonetic_distance(item['text'], new) <= 0.45]
        if not any(item['text'] == new for item in ranked):
            continue
        result.append({'kind': 'intra', 'segment_ids': [segment['segment_id']],
            'source_fragment': old, 'observed_phrases': [old, new],
            'left_context': source[max(0, a-15):a], 'right_context': source[b:b+15],
            'lexical_candidates': ranked[:6]})
    return result[:2]


def seam_candidate(left: dict, right: dict, decodes: list[str],
                   ranker: LexicalRanker, *, hard_cut_samples: int = 8 * 16000) -> dict | None:
    if (left['canonical_sample_end'] != right['canonical_sample_start'] or
            left['canonical_sample_end'] - left['canonical_sample_start'] != hard_cut_samples):
        return None
    item = {'left_raw_text': left['text'], 'right_raw_text': right['text']}
    proposal = local_candidates(item, decodes, ranker)
    if proposal['status'] != 'proposed_not_verified':
        return None
    source = proposal['source_fragment']
    # A candidate must be anchored at the physical cut, never a distant phrase.
    a, b = comparable(left['text']), comparable(right['text'])
    splits = [(k, len(source)-k) for k in range(len(source)+1)
              if a.endswith(source[:k]) and b.startswith(source[k:])]
    if len(splits) != 1:
        return None
    k, m = splits[0]
    lexical = [item for item in proposal['lexical_candidates']
               if any(phonetic_distance(item['text'], heard) <= 0.45
                      for heard in proposal['observed_phrases'])]
    if not lexical:
        return None
    return {'kind': 'seam', 'segment_ids': [left['segment_id'], right['segment_id']],
        'source_fragment': source, 'source_split': [k, m],
        'observed_phrases': proposal['observed_phrases'],
        'left_context': proposal['left_context'], 'right_context': proposal['right_context'],
        'lexical_candidates': lexical[:6]}


def seam_risk(left_text: str, right_text: str, preview_text: str,
              ranker: LexicalRanker) -> bool:
    """Spend two bridge decodes only where the cut has cheap evidence of loss."""
    left, right, preview = comparable(left_text), comparable(right_text)[:12], comparable(preview_text)[:12]
    if not left or len(right) < 3:
        return False
    if ranker.likely_bound_final(left[-1]):
        return True
    if len(preview) < 3:
        return False
    changes = SequenceMatcher(None, right, preview, autojunk=False).get_opcodes()
    for index, (tag, a, b, c, d) in enumerate(changes):
        if tag == 'equal' and a >= 2:
            return False
        if tag != 'equal':
            return (a < 2 and abs((b-a)-(d-c)) in (1, 2) and
                    any(op == 'equal' and end-start >= 3
                        for op, start, end, _, _ in changes[index+1:]))
    return False


def chosen_edits(candidate: dict, choice: str, segments: dict) -> list[dict]:
    """Convert a bounded proposal to atomic full-text replacements."""
    if (choice not in [item['text'] for item in candidate['lexical_candidates']] or
            choice == candidate['source_fragment']):
        return []
    ids = candidate['segment_ids']
    if candidate['kind'] == 'intra':
        item = segments[ids[0]]
        old = item['text']
        source = candidate['source_fragment']
        if old.count(source) != 1:
            return []
        new = old.replace(source, choice, 1)
        pairs = [(item, new)]
    else:
        left, right = (segments[key] for key in ids)
        k, m = candidate['source_split']
        ltext, rtext = left['text'], right['text']
        core = ltext.rstrip('，。！？；,.!?;')
        if k and not core.endswith(candidate['source_fragment'][:k]):
            return []
        if m and not rtext.startswith(candidate['source_fragment'][k:]):
            return []
        # A punctuation mark inferred at an ASR hard cut is not lexical evidence.
        new_left = core[:-k] if k else core
        new_right = choice + rtext[m:]
        pairs = [(left, new_left), (right, new_right)]
    if any(not new.strip() for _, new in pairs):
        return []
    return [{'segment_id': item['segment_id'], 'previous_revision': item.get('text_revision', 0),
             'revision': item.get('text_revision', 0) + 1,
             'before_sha256': text_hash(item['text']), 'text': new}
            for item, new in pairs if new != item['text']]


def strong_acoustic_choice(candidate: dict) -> str | None:
    """Skip a slow LLM only when one actually heard phrase has a wide text lead."""
    if candidate['kind'] != 'seam' or len(candidate['lexical_candidates']) < 2:
        return None
    options = sorted(candidate['lexical_candidates'],
                     key=lambda item: item.get('text_score', float('-inf')), reverse=True)
    best, runner_up = options[:2]
    if (best.get('source') == 'acoustic_window' and best['text'] in candidate['observed_phrases']
            and best.get('phonetic_cost') == 0 and
            best['text'] != candidate['source_fragment'] and
            best['text_score'] - runner_up['text_score'] >= 8):
        return best['text']
    return None
