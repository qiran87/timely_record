"""Conservative, bounded right-context ASR revisions for recent hard cuts.

The audio observations are independent SenseVoice decodes of overlapping
windows ending one, two, or three seconds after a cut.  This module has no
meeting-specific vocabulary.  It never infers a speaker from fluent text.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256

try:
    from .boundary_lexical import bridge_difference, comparable
except ImportError:
    from boundary_lexical import bridge_difference, comparable


_END_PUNCTUATION = "，。！？；,.!?;"
_CRITICAL = set("不没无未非")


def speaker_gate(left: dict, right: dict, *, policy: str = "strict") -> str | None:
    """State whether moving a seam phrase to the right can preserve attribution.

    A right ``unknown`` label asserts no speaker. An ``overlap`` label may be
    used after an assigned left label only if it still contains that speaker.
    Changing an unknown left label to a precise right speaker is never safe
    without word-level audio alignment.
    """
    left_status, right_status = left.get("speaker_status"), right.get("speaker_status")
    left_ids, right_ids = left.get("speaker_ids"), right.get("speaker_ids")
    if (left_status in ("assigned", "overlap") and left_status == right_status and
            left_ids == right_ids):
        return "same_acoustic_label"
    if policy == "strict":
        return None
    if policy != "uncertain_right_v1":
        raise ValueError("Unknown speaker gate policy")
    if (right_status == "unknown" and right_ids == [] and
            left_status in ("assigned", "overlap", "unknown")):
        return "unassigned_right"
    if (left_status == "assigned" and isinstance(left_ids, list) and
            len(left_ids) == 1 and right_status == "overlap" and
            isinstance(right_ids, list) and left_ids[0] in right_ids):
        return "right_overlap_contains_left"
    return None


def propose_revision(left: dict, right: dict, previous_audio_text: str,
                     current_audio_text: str, *, speaker_policy: str = "strict") -> dict | None:
    """Accept an anchored seam phrase heard in two successive audio windows.

    The shorter window need only confirm the left anchor and replacement;
    it may not yet contain the right anchor. The longer window must anchor
    both sides uniquely. Changes to negation or numbers are withheld.
    """
    gate = speaker_gate(left, right, policy=speaker_policy)
    if (left.get("session_id") != right.get("session_id") or
            left.get("canonical_sample_end") != right.get("canonical_sample_start") or
            gate is None):
        return None
    difference = bridge_difference(left["text"], right["text"], current_audio_text,
                                   max_gap=10)
    if difference is None:
        return None
    old, new = difference["source_fragment"], difference["acoustic_fragment"]
    if (not 3 <= len(new) <= 6 or len(old) > 4 or len(new) <= len(old) or
            not 3 <= len(difference["left_anchor"]) or
            not 3 <= len(difference["right_anchor"]) or
            any(char.isdigit() for char in old + new) or
            _CRITICAL.intersection(old + new)):
        return None
    prior = comparable(previous_audio_text)
    # The shorter observation may disagree on a word *before* the seam. Its
    # last three anchored characters plus the new phrase must still agree.
    stable = difference["left_anchor"][-3:] + new
    if prior.count(stable) != 1:
        return None
    after = prior[prior.index(stable) + len(stable):]
    if after and after[0] != difference["right_anchor"][0]:
        return None
    left_text, right_text = left["text"], right["text"]
    left_core = left_text.rstrip(_END_PUNCTUATION)
    ways = [(k, len(old) - k) for k in range(len(old) + 1)
            if left_core.endswith(old[:k]) and right_text.startswith(old[k:])]
    if len(ways) != 1:
        return None
    k, m = ways[0]
    revised_left = left_core[:-k] if k else left_core
    revised_right = new + right_text[m:]
    if (not revised_left.strip() or not revised_right.strip() or
            revised_left == left_text and revised_right == right_text):
        return None
    return {"seam_sample": left["canonical_sample_end"],
            "segment_ids": [left["id"], right["id"]],
            "speaker_gate": gate,
            "old_fragment": old, "heard_fragment": new,
            "left_anchor": difference["left_anchor"],
            "right_anchor": difference["right_anchor"],
            "edits": [{"segment_id": left["id"], "before_sha256": sha256(left_text.encode()).hexdigest(),
                       "text": revised_left},
                      {"segment_id": right["id"], "before_sha256": sha256(right_text.encode()).hexdigest(),
                       "text": revised_right}]}


def propose_local_seam_revision(left: dict, right: dict, previous_audio_text: str,
                                current_audio_text: str, *,
                                speaker_policy: str = "strict") -> dict | None:
    """Recover one small, stable edit at a hard cut despite later ASR disagreement.

    Both independently decoded windows must contain the same *unique* left
    anchor, corrected phrase and right anchor. Only a few source characters
    touching the cut may change. The existing whole-bridge reviewer remains
    the first choice; this is a bounded fallback for a local stable island.
    """
    gate = speaker_gate(left, right, policy=speaker_policy)
    if (left.get("session_id") != right.get("session_id") or
            left.get("canonical_sample_end") != right.get("canonical_sample_start") or
            gate is None):
        return None
    left_text, right_text = left["text"], right["text"]
    left_core = left_text.rstrip(_END_PUNCTUATION)
    first, second = comparable(previous_audio_text), comparable(current_audio_text)
    if min(len(left_core), len(right_text), len(first), len(second)) < 4:
        return None
    candidates = {}
    # An edit can straddle the physical cut or sit within the final two
    # characters of either side. Longer changes need the conservative path.
    for left_count in range(3):
        for right_count in range(3):
            old = left_core[len(left_core)-left_count:] + right_text[:right_count]
            if (not old or len(old) > 3 or not all(c.isalnum() for c in old) or
                    any(c.isdigit() or c in _CRITICAL for c in old)):
                continue
            prefix = left_core[:len(left_core)-left_count] if left_count else left_core
            suffix = right_text[right_count:]
            for anchor_length in (6, 5, 4):
                anchor_left = comparable(prefix[-anchor_length:])
                if len(anchor_left) != anchor_length:
                    continue
                for right_length in (4, 3, 2):
                    anchor_right = comparable(suffix[:right_length])
                    if len(anchor_right) != right_length:
                        continue
                    if comparable(left_core + right_text).count(
                            anchor_left + comparable(old) + anchor_right) != 1:
                        continue
                    for window_index, decoded in enumerate((first, second)):
                        starts = []
                        cursor = 0
                        while (cursor := decoded.find(anchor_left, cursor)) >= 0:
                            begin = cursor + len(anchor_left)
                            for end in range(begin+1, min(begin+6, len(decoded)+1)):
                                if decoded.startswith(anchor_right, end):
                                    starts.append(decoded[begin:end])
                            cursor += 1
                        if window_index == 0:
                            first_values = starts
                        else:
                            second_values = starts
                    if len(first_values) != 1 or first_values != second_values:
                        continue
                    new = first_values[0]
                    if (new == old or abs(len(new)-len(old)) > 2 or
                            any(c.isdigit() or c in _CRITICAL for c in new)):
                        continue
                    # Keep the source cut as a text boundary. Added characters
                    # beyond the old left suffix go to the right source, where
                    # span rebase will leave their speaker unknown until audio
                    # evidence can recover it.
                    split = min(left_count, len(new))
                    revised_left = prefix + new[:split]
                    revised_right = new[split:] + suffix
                    if not revised_left.strip() or not revised_right.strip():
                        continue
                    key = (revised_left, revised_right)
                    score = (len(old)+len(new), -anchor_length-right_length)
                    if key not in candidates or score < candidates[key][0]:
                        candidates[key] = (score, old, new, anchor_left, anchor_right)
    if len(candidates) != 1:
        return None
    (revised_left, revised_right), (_, old, new, anchor_left, anchor_right) = next(iter(candidates.items()))
    return {"seam_sample": left["canonical_sample_end"],
            "segment_ids": [left["id"], right["id"]], "speaker_gate": gate,
            "local_seam": True,
            "old_fragment": old, "heard_fragment": new,
            "left_anchor": anchor_left, "right_anchor": anchor_right,
            "edits": [{"segment_id": left["id"], "before_sha256": sha256(left_text.encode()).hexdigest(),
                       "text": revised_left},
                      {"segment_id": right["id"], "before_sha256": sha256(right_text.encode()).hexdigest(),
                       "text": revised_right}]}


def apply_revision(segments: list[dict], proposal: dict) -> list[dict] | None:
    """Return a revised copy only if both source text hashes still match."""
    by_id = {segment["id"]: segment for segment in segments}
    edits = proposal["edits"]
    if (len(edits) != 2 or len(set(edit["segment_id"] for edit in edits)) != 2 or
            any(edit["segment_id"] not in by_id or
                sha256(by_id[edit["segment_id"]]["text"].encode()).hexdigest() != edit["before_sha256"]
                for edit in edits)):
        return None
    revised = deepcopy(segments)
    indexed = {segment["id"]: segment for segment in revised}
    for edit in edits:
        item = indexed[edit["segment_id"]]
        if item["text"] != edit["text"]:
            item["text"] = edit["text"]
            item["text_revision"] = item.get("text_revision", 0) + 1
    return revised
