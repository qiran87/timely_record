"""Bounded, user-specified exact corrections for confirmed live ASR text.

Rules are per capture request. They never change the raw ASR observation and
never generate a replacement merely from a target word's pronunciation.
"""
from __future__ import annotations

import unicodedata


class HotwordConfigError(ValueError):
    pass


def _word(value: object) -> bool:
    return (isinstance(value, str) and 2 <= len(value) <= 24 and value == value.strip()
            and all(unicodedata.category(char)[0] in ('L', 'N') or char in '·-'
                    for char in value))


class ExactHotwords:
    def __init__(self, rules: object):
        if not isinstance(rules, list) or len(rules) > 32:
            raise HotwordConfigError('Expected at most 32 explicit hotword rules')
        pairs = []
        seen = set()
        for item in rules:
            if (not isinstance(item, dict) or set(item) != {'wrong', 'right'} or
                    not _word(item['wrong']) or not _word(item['right']) or
                    item['wrong'] == item['right'] or item['wrong'] in item['right'] or
                    item['wrong'] in seen):
                raise HotwordConfigError('Invalid or ambiguous hotword rule')
            seen.add(item['wrong'])
            pairs.append((item['wrong'], item['right']))
        self.pairs = tuple(sorted(pairs, key=lambda pair: (-len(pair[0]), pair[0])))

    @staticmethod
    def _latin_boundary(text: str, start: int, end: int) -> bool:
        """Avoid matching a Latin/digit fragment inside a larger token."""
        def ascii_word(char: str) -> bool:
            return char.isascii() and char.isalnum()
        return not ((start and ascii_word(text[start - 1]) and ascii_word(text[start])) or
                    (end < len(text) and ascii_word(text[end - 1]) and ascii_word(text[end])))

    def apply(self, text: str) -> tuple[str, list[dict]]:
        if not self.pairs or not text:
            return text, []
        matches = []
        occupied = []
        for wrong, right in self.pairs:
            pos = text.find(wrong)
            while pos >= 0:
                end = pos + len(wrong)
                if (self._latin_boundary(text, pos, end) and
                        not any(pos < b and end > a for a, b in occupied)):
                    matches.append({'start': pos, 'end': end, 'wrong': wrong, 'right': right})
                    occupied.append((pos, end))
                pos = text.find(wrong, pos + 1)
        if not matches:
            return text, []
        matches.sort(key=lambda item: item['start'])
        pieces = []
        cursor = 0
        for item in matches:
            pieces.extend((text[cursor:item['start']], item['right']))
            cursor = item['end']
        pieces.append(text[cursor:])
        return ''.join(pieces), matches
