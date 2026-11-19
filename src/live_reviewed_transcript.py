"""Apply source-bound reviewed decisions to an archived live transcript.

The acoustic journal and raw_asr_text stay immutable. An automatic decision
requires two acoustic windows, a bounded lexical candidate and a context vote.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256


class TranscriptRevisionError(ValueError):
    pass


_SEAM_PUNCTUATION = frozenset('。！？.!?，,；;')


def _text_hash(value: str) -> str:
    return sha256(value.encode('utf-8')).hexdigest()


def automatic_boundary_decisions(transcript: dict, review: dict) -> list[dict]:
    """Select conservative seam edits from independent audio and context votes.

    An empty list is a valid abstention. There are no vocabulary or meeting
    specific rules here; a candidate must be present in this review's evidence.
    """
    segments = {(item['session_id'], item['id']): item for item in transcript['segments']}
    result = []
    used_refs = set()
    for row in review.get('candidates', []):
        if (row.get('status') != 'proposed_not_verified' or
                row.get('context_status') != 'proposed_not_verified' or
                not isinstance(row.get('acoustic_decodes'), list) or
                len(row['acoustic_decodes']) != 2 or
                not all(isinstance(value, str) and value.strip() for value in row['acoustic_decodes']) or
                not isinstance(row.get('observed_phrases'), list) or
                not row['observed_phrases']):
            continue
        candidate = row.get('context_choice')
        lexical = [item for item in row.get('lexical_candidates', []) if
                   item.get('text') == candidate and
                   isinstance(item.get('phonetic_cost'), (int, float)) and
                   0 <= item['phonetic_cost'] <= 0.45]
        if len(lexical) != 1 or not isinstance(candidate, str) or not candidate:
            continue
        key = row.get('session_id')
        left = segments.get((key, row.get('left_segment_id')))
        right = segments.get((key, row.get('right_segment_id')))
        source = row.get('source_fragment')
        if (not left or not right or left.get('text', left['raw_asr_text']) != left['raw_asr_text'] or
                right.get('text', right['raw_asr_text']) != right['raw_asr_text'] or
                not isinstance(source, str) or not source or
                not left['raw_asr_text'].endswith('。') or
                not right['raw_asr_text'].startswith(source) or
                left.get('canonical_sample_end') != right.get('canonical_sample_start') or
                left.get('canonical_sample_end') != row.get('boundary_canonical_sample') or
                _text_hash(left['raw_asr_text']) != row.get('left_raw_sha256') or
                _text_hash(right['raw_asr_text']) != row.get('right_raw_sha256')):
            continue
        refs = {(key, left['id']), (key, right['id'])}
        if refs & used_refs:
            continue
        used_refs.update(refs)
        result.append({'session_id': key,
            'boundary_canonical_sample': row['boundary_canonical_sample'],
            'left_segment_id': left['id'], 'right_segment_id': right['id'],
            'left_raw_sha256': row['left_raw_sha256'],
            'right_raw_sha256': row['right_raw_sha256'],
            'remove_left_punctuation': '。', 'replace_right_prefix': source,
            'with_candidate': candidate})
    return result


def apply_approved_boundary_edits(transcript: dict, review: dict,
                                  approval: dict) -> tuple[list[dict], list[dict]]:
    """Return revised segments and a replayable edit ledger.

    Each decision names one reviewed hard cut, both original segments and
    their exact raw-text hashes. Only a confirmed right-hand candidate can be
    inserted; at most one trailing punctuation mark may be removed on the
    left, so a cross-cut word remains readable without moving sample times.
    """
    if (approval.get('schema_version') != 'live.boundary_approval.v1' or
            review.get('schema_version') != 'live.boundary_review.experimental.v1' or
            review.get('status') != 'completed' or
            review.get('automatic_text_edits') != 0 or
            approval.get('review_id') != review.get('review_id') or
            approval.get('parent_run_id') != review.get('parent_run_id') or
            approval.get('parent_text_input_hash') != review.get('parent_text_input_hash') or
            transcript.get('text_input_hash') != review.get('parent_text_input_hash') or
            not isinstance(approval.get('decisions'), list) or
            not approval['decisions']):
        raise TranscriptRevisionError('Review or approval identity mismatch')
    rows = {(row['session_id'], row['boundary_canonical_sample']): row
            for row in review.get('candidates', [])}
    if len(rows) != len(review.get('candidates', [])):
        raise TranscriptRevisionError('Duplicate review boundary')
    segments = deepcopy(transcript['segments'])
    by_ref = {(item['session_id'], item['id']): index
              for index, item in enumerate(segments)}
    if len(by_ref) != len(segments):
        raise TranscriptRevisionError('Duplicate source segment')
    used = set()
    ledger = []
    for decision in approval['decisions']:
        if set(decision) != {'session_id', 'boundary_canonical_sample',
                             'left_segment_id', 'right_segment_id',
                             'left_raw_sha256', 'right_raw_sha256',
                             'remove_left_punctuation', 'replace_right_prefix',
                             'with_candidate'}:
            raise TranscriptRevisionError('Invalid approval fields')
        key = decision['session_id'], decision['boundary_canonical_sample']
        row = rows.get(key)
        if (key in used or not row or row.get('status') != 'proposed_not_verified' or
                row.get('context_status') != 'proposed_not_verified' or
                row.get('context_choice') != decision['with_candidate'] or
                row.get('source_fragment') != decision['replace_right_prefix'] or
                row.get('left_segment_id') != decision['left_segment_id'] or
                row.get('right_segment_id') != decision['right_segment_id'] or
                row.get('left_raw_sha256') != decision['left_raw_sha256'] or
                row.get('right_raw_sha256') != decision['right_raw_sha256']):
            raise TranscriptRevisionError('Decision does not match reviewed candidate')
        used.add(key)
        left_ref = decision['session_id'], decision['left_segment_id']
        right_ref = decision['session_id'], decision['right_segment_id']
        left_index, right_index = by_ref.get(left_ref), by_ref.get(right_ref)
        if (left_index is None or right_index != left_index + 1 or
                any(ref in {left_ref, right_ref} for prior in ledger
                    for ref in (tuple(prior['left_ref']), tuple(prior['right_ref'])))):
            raise TranscriptRevisionError('Segments are not one untouched adjacent seam')
        left, right = segments[left_index], segments[right_index]
        if (left['canonical_sample_end'] != right['canonical_sample_start'] or
                left['canonical_sample_end'] != decision['boundary_canonical_sample'] or
                _text_hash(left['raw_asr_text']) != decision['left_raw_sha256'] or
                _text_hash(right['raw_asr_text']) != decision['right_raw_sha256'] or
                left.get('text') != left['raw_asr_text'] or
                right.get('text') != right['raw_asr_text']):
            raise TranscriptRevisionError('Source span or raw text changed')
        punct = decision['remove_left_punctuation']
        old_prefix = decision['replace_right_prefix']
        candidate = decision['with_candidate']
        if (not isinstance(punct, str) or punct not in _SEAM_PUNCTUATION or
                not left['raw_asr_text'].endswith(punct) or
                not isinstance(old_prefix, str) or not old_prefix or
                not right['raw_asr_text'].startswith(old_prefix) or
                not isinstance(candidate, str) or not candidate or
                candidate not in [item['text'] for item in row.get('lexical_candidates', [])]):
            raise TranscriptRevisionError('Approved edit is not a bounded seam edit')
        left['text'] = left['raw_asr_text'][:-len(punct)]
        right['text'] = candidate + right['raw_asr_text'][len(old_prefix):]
        ledger.append({'left_ref': list(left_ref), 'right_ref': list(right_ref),
                       'boundary_canonical_sample': decision['boundary_canonical_sample'],
                       'left_before_sha256': decision['left_raw_sha256'],
                       'right_before_sha256': decision['right_raw_sha256'],
                       'left_after_sha256': _text_hash(left['text']),
                       'right_after_sha256': _text_hash(right['text']),
                       'review_id': review['review_id']})
    return segments, ledger
