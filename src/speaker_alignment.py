"""Conservative assignment of timed transcript spans to diarization turns."""
from __future__ import annotations


def assign_speakers(start_ms: int, end_ms: int, turns: list[dict], uncertain: bool = False):
    if uncertain:
        return [], "unknown", ["diarization_uncertain", "speaker_overclustered"]
    span = end_ms - start_ms
    occupancy = {}
    active = []
    for turn in turns:
        start = max(start_ms, turn["start_ms"])
        end = min(end_ms, turn["end_ms"])
        if end <= start:
            continue
        speaker = turn["speaker_id"]
        occupancy[speaker] = occupancy.get(speaker, 0) + end - start
        active.append((start, end, speaker))
    if not occupancy:
        return [], "unknown", ["diarization_uncertain"]
    ranked = sorted(occupancy, key=lambda speaker: (-occupancy[speaker], speaker))
    substantial = [speaker for speaker in ranked if occupancy[speaker] >= max(200, span * 0.2)]
    concurrency = {}
    for i, (a_start, a_end, a_speaker) in enumerate(active):
        for b_start, b_end, b_speaker in active[i + 1:]:
            if a_speaker == b_speaker:
                continue
            common = max(0, min(a_end, b_end) - max(a_start, b_start))
            if common:
                key = frozenset((a_speaker, b_speaker))
                concurrency[key] = concurrency.get(key, 0) + common
    meaningful_overlap = max(concurrency.values(), default=0) >= max(200, span * 0.1)
    if len(substantial) == 1 and occupancy[substantial[0]] >= span * 0.6 and not meaningful_overlap:
        return substantial, "assigned", []
    if len(substantial) >= 2:
        # Only mark the whole text span as simultaneous when every significant
        # speaker pair overlaps for a material part of that same span.
        pairs = [frozenset((a, b)) for i, a in enumerate(substantial) for b in substantial[i + 1:]]
        if pairs and all(concurrency.get(pair, 0) >= max(200, span * 0.2) for pair in pairs):
            return substantial, "overlap", []
        return [], "unknown", ["diarization_uncertain", "multi_speaker_segment"]
    return [], "unknown", ["diarization_uncertain"]
