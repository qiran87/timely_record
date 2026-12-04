"""Bounded text/acoustic candidates for archived hard-cut review.

The ranking is a proposal, never a confidence probability or an edit to the
confirmed journal. No meeting-specific terms, corrections, or thresholds live
in this module.
"""
from __future__ import annotations

from functools import lru_cache
import math
import unicodedata


def comparable(value: str) -> str:
    return ''.join(char.lower() for char in value if char.isalnum())


def bridge_difference(left_text: str, right_text: str, decoded: str,
                      *, max_gap: int = 6) -> dict | None:
    """Find one uniquely anchored local difference around an audio seam.

    Text anchors only locate a *candidate*; they do not give word timing.
    Ambiguous repeated anchors are rejected instead of deleting repetitions.
    """
    left, right, bridge = (comparable(left_text)[-40:],
                           comparable(right_text)[:40], comparable(decoded))
    if min(len(left), len(right), len(bridge)) < 2:
        return None
    choices = []
    for n_left in range(2, 6):
        for left_end in range(max(n_left, len(left) - max_gap), len(left) + 1):
            anchor_left = left[left_end - n_left:left_end]
            if bridge.count(anchor_left) != 1 or left.count(anchor_left) != 1:
                continue
            bridge_left_end = bridge.index(anchor_left) + n_left
            for n_right in range(2, 6):
                for right_start in range(min(max_gap + 1, len(right) - n_right + 1)):
                    anchor_right = right[right_start:right_start + n_right]
                    if bridge.count(anchor_right) != 1 or right.count(anchor_right) != 1:
                        continue
                    bridge_right_start = bridge.index(anchor_right)
                    if bridge_right_start < bridge_left_end:
                        continue
                    old = left[left_end:] + right[:right_start]
                    new = bridge[bridge_left_end:bridge_right_start]
                    if not (old or new) or len(old) > max_gap or len(new) > max_gap:
                        continue
                    if old == new:
                        continue
                    # Anchors nearest the physical seam take priority over a
                    # longer matching phrase elsewhere in the two utterances.
                    score = (n_left + n_right) * 2 - 10 * ((len(left) - left_end) + right_start)
                    choices.append((score, old, new, anchor_left, anchor_right))
    if not choices:
        return None
    choices.sort(key=lambda item: -item[0])
    top = choices[0][0]
    edits = {(item[1], item[2]) for item in choices if item[0] == top}
    if len(edits) != 1:
        return None
    _, old, new, anchor_left, anchor_right = choices[0]
    return {"source_fragment": old, "acoustic_fragment": new,
            "left_anchor": anchor_left, "right_anchor": anchor_right,
            "anchor_score": top}


@lru_cache(maxsize=131072)
def pronunciation(word: str) -> tuple[tuple[str, str, str], ...]:
    from pypinyin import Style, lazy_pinyin
    normal = lazy_pinyin(word, style=Style.NORMAL, strict=False)
    initials = lazy_pinyin(word, style=Style.INITIALS, strict=False)
    finals = lazy_pinyin(word, style=Style.FINALS, strict=False)
    return tuple(zip(normal, initials, finals))


def _edit_distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, char in enumerate(a, 1):
        new = [i]
        for j, other in enumerate(b, 1):
            new.append(min(new[-1] + 1, row[j] + 1, row[j - 1] + (char != other)))
        row = new
    return row[-1]


_CONFUSABLE_INITIALS = {frozenset(pair) for pair in (
    ('n', 'l'), ('zh', 'z'), ('ch', 'c'), ('sh', 's'))}


def phonetic_distance(word: str, heard: str) -> float:
    if len(word) != len(heard) or not 1 <= len(word) <= 4:
        return math.inf
    total = 0.0
    for (syllable, initial, final), (other, other_initial, other_final) in zip(
            pronunciation(word), pronunciation(heard)):
        if syllable == other:
            continue
        if initial == other_initial and _edit_distance(final, other_final) == 1:
            total += 0.35
        elif final == other_final and frozenset((initial, other_initial)) in _CONFUSABLE_INITIALS:
            total += 0.45
        else:
            return math.inf
    return total


def _han_word(word: str) -> bool:
    return 2 <= len(word) <= 4 and all('CJK UNIFIED IDEOGRAPH' in unicodedata.name(ch, '')
                                            for ch in word)


class LexicalRanker:
    """Jieba corpus-frequency language prior plus a bounded pinyin channel.

    `jieba` supplies a generic lexicon, not meeting-specific answers. The
    frequency prior is only a coarse textual-context score; it never proves
    acoustic correctness.
    """

    def __init__(self, min_frequency: int = 20):
        import jieba
        jieba.initialize()
        self.jieba = jieba
        self.total = max(1, jieba.dt.total)
        by_size = {length: [] for length in (2, 3, 4)}
        self.max_prefix2 = {}
        for word, frequency in jieba.dt.FREQ.items():
            if (_han_word(word) and frequency and frequency >= min_frequency):
                by_size[len(word)].append((word, frequency))
                if len(word) == 2:
                    self.max_prefix2[word[0]] = max(self.max_prefix2.get(word[0], 0), frequency)
        self.by_size = by_size
        # Build once before capture. A query then visits only pronunciations
        # reachable within the same acoustic budget as phonetic_distance.
        # Keep the original distance function as the final authority so the
        # index cannot broaden the candidate set.
        self.phonetic_index = {length: {} for length in (2, 3, 4)}
        self.syllables = set()
        for length, words in by_size.items():
            index = self.phonetic_index[length]
            for word, _ in words:
                signature = pronunciation(word)
                index.setdefault(signature, []).append(word)
                self.syllables.update(signature)
        self.syllables = tuple(self.syllables)

    @staticmethod
    def _syllable_cost(source, candidate):
        syllable, initial, final = source
        other, other_initial, other_final = candidate
        if syllable == other:
            return 0.0
        if initial == other_initial and _edit_distance(final, other_final) == 1:
            return 0.35
        if final == other_final and frozenset((initial, other_initial)) in _CONFUSABLE_INITIALS:
            return 0.45
        return math.inf

    def phonetic_candidates(self, source: str) -> set[str]:
        """Return exactly the generic-lexicon words within the 0.9 budget."""
        if not _han_word(source):
            return set()
        choices = []
        for syllable in pronunciation(source):
            choices.append([(other, cost) for other in self.syllables
                            if (cost := self._syllable_cost(syllable, other)) <= 0.9])
        index = self.phonetic_index[len(source)]
        found = set()

        def visit(position, signature, cost):
            if position == len(choices):
                for word in index.get(tuple(signature), ()):
                    if phonetic_distance(word, source) <= 0.9:
                        found.add(word)
                return
            for other, extra in choices[position]:
                if cost + extra <= 0.9:
                    signature.append(other)
                    visit(position + 1, signature, cost + extra)
                    signature.pop()

        visit(0, [], 0.0)
        return found

    def likely_bound_final(self, char: str) -> bool:
        """One-character tail more often begins a common two-character word."""
        standalone = self.jieba.get_FREQ(char) or 0
        joined = self.max_prefix2.get(char, 0)
        return joined >= 1000 and joined >= max(1, standalone)

    def text_score(self, left: str, word: str, right: str) -> float:
        sentence = comparable(left[-12:] + word + right[:12])
        return sum(math.log(max(self.jieba.get_FREQ(piece) or 1, 1) / self.total)
                   for piece in self.jieba.cut(sentence, HMM=False))

    def rank(self, observed: list[str], left: str, right: str, *, limit: int = 6) -> list[dict]:
        heard = [comparable(text) for text in observed]
        heard = list(dict.fromkeys(text for text in heard if _han_word(text)))
        if not heard or not 1 <= limit <= 12:
            return []
        candidates = set(heard)
        for source in heard:
            candidates.update(self.phonetic_candidates(source))
        ranked = []
        for word in candidates:
            distance = min(phonetic_distance(word, source) for source in heard)
            if not math.isfinite(distance):
                continue
            # A corpus prior and a measured pronunciation disagreement stay
            # separate in the output; this combined score is not a posterior.
            text = self.text_score(left, word, right)
            combined = text - distance
            ranked.append({"text": word, "phonetic_cost": round(distance, 3),
                           "text_score": round(text, 3), "rank_score": round(combined, 3),
                           "source": "acoustic_window" if word in heard else "general_lexicon"})
        ranked.sort(key=lambda item: (-item['rank_score'], item['phonetic_cost'], item['text']))
        # Keep the actual decodes available to the context chooser even when
        # their dictionary prior is low. A corpus prior must not silently
        # erase the acoustic observations it is supposed to compare.
        acoustic = [item for item in ranked if item['source'] == 'acoustic_window']
        kept = {item['text'] for item in acoustic[:limit]}
        for item in ranked:
            if len(kept) >= limit:
                break
            kept.add(item['text'])
        return [item for item in ranked if item['text'] in kept]
