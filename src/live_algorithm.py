"""Pure, bounded decisions for the isolated live transcription experiment.

No audio or probability matrix is serialized by this module. Thresholds are
experiment parameters, not calibrated speaker confidence scores.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
import re
from typing import Iterable

SAMPLE_RATE = 16000


@dataclass(frozen=True)
class AlgorithmConfig:
    vad_on: float = 0.5
    tail_silence_ms: int = 350
    min_speech_ms: int = 250
    speaker_on: float = 0.55
    speaker_off: float = 0.35
    speaker_margin: float = 0.20
    speaker_min_frames: int = 3
    speaker_hysteresis_ms: int = 160
    max_segment_ms: int = 8000
    decode_context_ms: int = 500
    second_decode_budget_ms: int = 1000
    pcm_limit_samples: int = 17 * SAMPLE_RATE
    input_queue_limit_samples: int = 2 * SAMPLE_RATE
    nemo_poll_ms: int = 200

    def digest(self) -> str:
        return sha256(json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class WholeSpanConfig(AlgorithmConfig):
    """Opt-in longer final-ASR span; B1/B2 hashes and behavior stay fixed."""

    max_segment_ms: int = 10000


@dataclass(frozen=True)
class LiveB2Config(AlgorithmConfig):
    """B2 hotword capability marker; retain the validated eight-second cut."""

    cut_policy: str = "hard_8s_v1"
    hotword_policy: str = "explicit_hotwords_v1"


@dataclass(frozen=True)
class LiveB4Config(LiveB2Config):
    """Opt-in B2-compatible context review, with its own config identity."""

    context_review_policy: str = "bounded_right_context_v1"


@dataclass(frozen=True)
class LiveB5Config(LiveB4Config):
    """Opt-in review for a seam whose right speaker remains uncertain."""

    context_review_policy: str = "bounded_right_context_speaker_v2"
    speaker_gate_policy: str = "uncertain_right_v1"
    uncertain_right_extra_windows_per_minute: int = 2


@dataclass(frozen=True)
class LiveB6Config(LiveB5Config):
    """Opt-in acoustic guard for a turn that begins before a text split."""

    speaker_tail_policy: str = "confirmed_successor_lookback_v1"
    speaker_tail_lookback_ms: int = 1500
    speaker_tail_min_early_ms: int = 320


@dataclass(frozen=True)
class LiveST1Config(LiveB6Config):
    """Acoustic turn timeline used by explicit ST1 and inherited by default ST2."""

    speaker_turn_policy: str = "bounded_acoustic_turn_v1"
    right_context_frames: int = 1
    candidate_min_ms: int = 80
    confirm_min_ms: int = 160
    max_retro_ms: int = 2500
    max_pending_ms: int = 1500


@dataclass(frozen=True)
class LiveST2Config(LiveST1Config):
    """Word-time attribution built on ST1; default source mode adds foreground review."""

    context_review_policy: str = "bounded_right_context_local_v1"
    word_alignment_policy: str = "bounded_acoustic_word_v5_onset_edge_rebase"
    max_alignment_candidates_per_minute: int = 2
    max_direct_alignment_events_per_minute: int = 12
    allow_cold_aligner_fallback: bool = False
    boundary_guard_ms: int = 160
    same_speaker_bridge_ms: int = 500


@dataclass(frozen=True)
class LiveST2ForegroundConfig(LiveST2Config):
    """Source-mode ST2 foreground baseline; the historical L23 hash stays unchanged."""

    foreground_review_policy: str = "pyannote_word_owner_v2"
    foreground_reviews_per_minute: int = 3


@dataclass(frozen=True)
class LiveST2OverlapConfig(LiveST2ForegroundConfig):
    """Opt-in source experiment; preserve the released ST2 configuration hash."""

    overlap_turn_refinement_policy: str = 'bounded_bilateral_lexical_seam_v1'
    overlap_text_review_policy: str = 'dual_redecode_clean_word_v1'
    overlap_text_reviews_per_minute: int = 1


@dataclass(frozen=True)
class LiveST2SuccessorConfig(LiveST2OverlapConfig):
    """Opt-in successor-confirmed review of a weak turn inside the prior source."""

    successor_tail_review_policy: str = 'bounded_successor_posterior_tail_v1'
    pcm_limit_samples: int = 20 * SAMPLE_RATE


class LiveOverloaded(RuntimeError):
    pass


class CanonicalFrameClock:
    """Reject rate/sequence discontinuities and bound 16 kHz clock drift.

    A source adapter must resample exactly once before passing the canonical
    sample count. This contract does not itself resample microphone audio.
    """

    def __init__(self):
        self.input_rate = None
        self.next_seq = 0
        self.next_input = 0
        self.next_canonical = 0

    def accept(self, seq: int, input_sample_start: int, input_rate: int,
               input_count: int, canonical_count: int) -> tuple[int, int]:
        if input_rate <= 0 or input_count <= 0 or canonical_count <= 0:
            raise ValueError("Invalid input or canonical frame geometry")
        if self.input_rate is None:
            self.input_rate = input_rate
        if (input_rate != self.input_rate or seq != self.next_seq or
                input_sample_start != self.next_input):
            raise ValueError("Input rate or sample clock changed within session")
        expected_end = round((input_sample_start + input_count) * SAMPLE_RATE / input_rate)
        actual_end = self.next_canonical + canonical_count
        if abs(expected_end - actual_end) > 1:
            raise ValueError("Resampling drift exceeds one canonical sample")
        start = self.next_canonical
        self.next_seq += 1
        self.next_input += input_count
        self.next_canonical = actual_end
        return start, actual_end


class PcmWindow:
    """A fixed-capacity mono PCM ring; referenced samples are never evicted."""

    def __init__(self, capacity: int):
        import numpy as np
        if not 0 < capacity <= 20 * SAMPLE_RATE:
            raise ValueError("PCM capacity must be within 20 seconds")
        self.data = np.empty(capacity, dtype=np.float32)
        self.capacity = capacity
        self.start = 0
        self.end = 0

    def append(self, sample_start: int, samples) -> None:
        import numpy as np
        values = np.asarray(samples, dtype=np.float32)
        if values.ndim != 1 or sample_start != self.end or not np.isfinite(values).all():
            raise ValueError("PCM must be contiguous mono samples")
        if self.end - self.start + len(values) > self.capacity:
            raise LiveOverloaded("LIVE_OVERLOADED: PCM hard limit reached")
        index = self.end % self.capacity
        first = min(len(values), self.capacity - index)
        self.data[index:index + first] = values[:first]
        if first < len(values):
            self.data[:len(values) - first] = values[first:]
        self.end += len(values)

    def read(self, start: int, end: int):
        import numpy as np
        if not self.start <= start <= end <= self.end:
            raise ValueError("PCM range has been released or not captured")
        a, b = start % self.capacity, end % self.capacity
        if end == start:
            return np.empty(0, dtype=np.float32)
        if a < b:
            return self.data[a:b].copy()
        return np.concatenate((self.data[a:], self.data[:b]))

    def release_before(self, sample_end: int) -> None:
        if not self.start <= sample_end <= self.end:
            raise ValueError("Invalid release point")
        self.start = sample_end

    @property
    def retained_samples(self) -> int:
        return self.end - self.start


def ms_start(sample: int) -> int:
    return sample * 1000 // SAMPLE_RATE


def ms_end(sample: int) -> int:
    return math.ceil(sample * 1000 / SAMPLE_RATE)


def bounded_quiet_cut(samples, absolute_start: int, limit_samples: int) -> int:
    """Choose the quietest 200-ms neighborhood in the final 2 s of a span.

    This is a cut candidate, not a claim that silence or a sentence boundary
    was detected. A caller must still preserve every sample after the cut.
    """
    import numpy as np
    pcm = np.asarray(samples, dtype=np.float32)
    if pcm.ndim != 1 or limit_samples <= 2 * SAMPLE_RATE or len(pcm) < limit_samples:
        raise ValueError("Invalid bounded cut input")
    earliest = limit_samples - 2 * SAMPLE_RATE
    latest = limit_samples
    candidates = []
    for point in range(earliest, latest + 1, 320):
        if point - 1600 < 0 or point + 1600 > len(pcm):
            continue
        window = pcm[point - 1600:point + 1600]
        candidates.append((float(np.mean(window * window)), point))
    return absolute_start + (min(candidates)[1] if candidates else latest)


def vad_absolute_range(epoch_start: int, local_start: int, length: int,
                       active_start: int | None = None) -> tuple[int, int]:
    """Map Sherpa VAD's reset-relative sample offset to session time."""
    if min(epoch_start, local_start, length) < 0:
        raise ValueError("Negative VAD sample index")
    start = epoch_start + local_start
    end = start + length
    if active_start is not None:
        if active_start < 0 or active_start > end:
            raise ValueError("Invalid active VAD start")
        start = min(start, active_start)
    return start, end


def speaker_evidence(frames: Iterable[tuple[int, tuple[float, ...]]],
                     frame_seconds: float, start: int, end: int,
                     config: AlgorithmConfig,
                     missing_ranges: Iterable[tuple[int, int]] = ()) -> dict:
    """Conservative acoustic label for one range, including sequential changes.

    Frames are indexed from session start. A full-span dominant label is never
    assigned when two stable speakers appear in sequence.
    """
    if any(start < gap_end and end > gap_start for gap_start, gap_end in missing_ranges):
        return {"speaker_ids": [], "speaker_status": "unknown",
                "flags": ["speaker_evidence_gap"], "change_points": [],
                "micro_turn_candidates": []}
    selected = []
    previous_label = None
    previous_sample = None
    for index, probabilities in frames:
        sample = round(index * frame_seconds * SAMPLE_RATE)
        if not start <= sample < end:
            continue
        if previous_sample is not None and sample - previous_sample > round(1.5 * frame_seconds * SAMPLE_RATE):
            previous_label = None
        previous_sample = sample
        ranked = sorted(enumerate(probabilities), key=lambda pair: pair[1], reverse=True)
        if not ranked:
            continue
        if len(ranked) > 1 and ranked[1][1] >= config.speaker_on and ranked[0][1] >= config.speaker_on:
            selected.append((sample, "overlap", tuple(f"speaker_{j + 1}" for j, p in ranked if p >= config.speaker_on)))
            previous_label = None
        elif ranked[0][1] >= config.speaker_on and (len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= config.speaker_margin):
            previous_label = f"speaker_{ranked[0][0] + 1}"
            selected.append((sample, previous_label, ()))
        elif (previous_label is not None and
              probabilities[int(previous_label.split("_")[1]) - 1] >= config.speaker_off and
              probabilities[int(previous_label.split("_")[1]) - 1] >= ranked[0][1] and
              all(p < config.speaker_on for j, p in ranked
                  if f"speaker_{j + 1}" != previous_label)):
            selected.append((sample, previous_label, ()))
        else:
            selected.append((sample, None, ()))
            previous_label = None
    runs = []
    for sample, label, supported in selected:
        if (runs and runs[-1][2] == label and
                sample - runs[-1][4] <= round(1.5 * frame_seconds * SAMPLE_RATE)):
            runs[-1][1] += 1
            runs[-1][3].update(supported)
            runs[-1][4] = sample
        else:
            runs.append([sample, 1, label, set(supported), sample])
    stable_frames = max(config.speaker_min_frames,
                        math.ceil(config.speaker_hysteresis_ms / (frame_seconds * 1000)))
    stable_runs = [r for r in runs if r[2] and r[2] != "overlap" and r[1] >= stable_frames]
    stable = {r[2] for r in stable_runs}
    overlap_runs = [r for r in runs if r[2] == "overlap" and r[1] >= stable_frames]
    micro = [{"sample_start": r[0],
              "sample_end": r[0] + round(r[1] * frame_seconds * SAMPLE_RATE),
              "speaker_status": "unknown", "speaker_candidate": r[2]}
             for r in runs if r[2] and r[2] != "overlap"
             and config.speaker_min_frames <= r[1] < stable_frames]
    if overlap_runs:
        overlap_speakers = set().union(*(run[3] for run in overlap_runs))
        return {"speaker_ids": sorted(overlap_speakers), "speaker_status": "overlap",
                "flags": ["text_attribution_uncertain"], "change_points": [],
                "micro_turn_candidates": micro}
    if len(stable) > 1:
        changes = [current[0] for previous, current in zip(stable_runs, stable_runs[1:])
                   if current[2] != previous[2]]
        return {"speaker_ids": [], "speaker_status": "unknown",
                "flags": ["multi_speaker_segment"], "change_points": changes,
                "micro_turn_candidates": micro}
    if len(stable) == 1:
        # A brief second voice may be real; do not turn it into the primary
        # speaker's words even if it cannot yet be assigned a stable ID.
        other_micro = [r for r in micro if r["speaker_candidate"] not in stable]
        if other_micro:
            return {"speaker_ids": [], "speaker_status": "unknown",
                    "flags": ["short_interjection_uncertain"], "change_points": [],
                    "micro_turn_candidates": micro}
        return {"speaker_ids": sorted(stable), "speaker_status": "assigned",
                "flags": [], "change_points": [], "micro_turn_candidates": micro}
    return {"speaker_ids": [], "speaker_status": "unknown",
            "flags": ["speaker_uncertain"], "change_points": [],
            "micro_turn_candidates": micro}


def confirmed_early_speaker_turn(
    frames: Iterable[tuple[int, tuple[float, ...]]], frame_seconds: float,
    left_start: int, boundary: int, right_end: int,
    old_speaker: str, new_speaker: str, config: LiveB6Config,
) -> int | None:
    """Find sustained, sub-onset successor evidence before a confirmed turn.

    This only marks the old text span as attribution-uncertain. It does not
    move words or change the acoustically confirmed split without word times.
    The successor must dominate every other channel for a continuous interval
    ending at the existing split, after the predecessor has fallen below its
    offset threshold. A later independently assigned successor is required by
    the caller; this function cannot create a speaker from text.
    """
    if not left_start < boundary < right_end or old_speaker == new_speaker:
        return None
    try:
        old_index = int(old_speaker.removeprefix("speaker_")) - 1
        new_index = int(new_speaker.removeprefix("speaker_")) - 1
    except ValueError:
        return None
    if old_index < 0 or new_index < 0:
        return None
    step = round(frame_seconds * SAMPLE_RATE)
    if step <= 0:
        return None
    earliest = max(left_start, boundary - config.speaker_tail_lookback_ms * SAMPLE_RATE // 1000)
    selected = []
    for index, probabilities in frames:
        sample = round(index * frame_seconds * SAMPLE_RATE)
        if earliest <= sample < boundary:
            if max(old_index, new_index) >= len(probabilities):
                return None
            selected.append((sample, probabilities))
    if not selected or boundary - selected[-1][0] > 2 * step:
        return None
    run_start = None
    previous = None
    for sample, probabilities in reversed(selected):
        successor = probabilities[new_index]
        competing = max((value for index, value in enumerate(probabilities)
                         if index != new_index), default=0.0)
        qualifies = (successor >= config.speaker_off and
                     successor - competing >= config.speaker_margin and
                     probabilities[old_index] < config.speaker_off and
                     competing < config.speaker_on)
        if not qualifies or previous is not None and previous - sample > round(1.5 * step):
            break
        run_start = sample
        previous = sample
    if run_start is None:
        return None
    minimum = config.speaker_hysteresis_ms * SAMPLE_RATE // 1000
    if (boundary - run_start < minimum or
            boundary - run_start < config.speaker_tail_min_early_ms * SAMPLE_RATE // 1000):
        return None
    return run_start


def confirmed_group(source_event_id: str, start: int, end: int, raw_text: str,
                    evidence: dict, config: AlgorithmConfig) -> dict:
    """One source event yields one conservative authoritative segment.

    Independent A/B/A decoding may replace this *before* submission only after
    a quality gate has been established from labeled data. Never split words by
    character position or append a second decode after submission.
    """
    if not 0 <= start < end or end - start > config.max_segment_ms * SAMPLE_RATE // 1000:
        raise ValueError("Invalid candidate range")
    return {"source_event_id": source_event_id,
            "algorithm_config_sha256": config.digest(),
            "segments": [{"segment_id": f"{source_event_id}:1", "sample_start": start,
                          "sample_end": end, "start_ms": ms_start(start), "end_ms": ms_end(end),
                          "raw_asr_text": raw_text, "timestamp_source": "chunk_core_approximate",
                          "speaker_ids": evidence["speaker_ids"],
                          "speaker_status": evidence["speaker_status"],
                          "flags": list(evidence["flags"])}]}


def verified_split_group(source_event_id: str, start: int, end: int, main_text: str,
                         parts: list[dict], config: AlgorithmConfig) -> dict | None:
    """Accept an acoustic A/B[/A] split only with independent, matching ASR.

    Each part must be independently decoded from a disjoint physical interval.
    A duplicate word spoken twice survives; a duplicate decoder hypothesis
    cannot create a second source event because concatenation must match the
    joint decode. Any ambiguity returns None for conservative single-segment
    submission. This is an A1 candidate rule pending labeled A2 validation.
    """
    if not 2 <= len(parts) <= 3 or not 0 <= start < end:
        return None
    cursor = start
    segments = []
    previous_speaker = None
    for index, part in enumerate(parts, 1):
        if part.get("sample_start") != cursor or not cursor < part.get("sample_end", cursor) <= end:
            return None
        evidence = part.get("speaker_evidence", {})
        speakers = evidence.get("speaker_ids", [])
        if evidence.get("speaker_status") != "assigned" or len(speakers) != 1:
            return None
        if index > 1 and speakers[0] == previous_speaker:
            return None
        text = part.get("independent_asr_text", "")
        if not isinstance(text, str) or not text.strip():
            return None
        segments.append({"segment_id": f"{source_event_id}:{index}",
                         "sample_start": cursor, "sample_end": part["sample_end"],
                         "start_ms": ms_start(cursor), "end_ms": ms_end(part["sample_end"]),
                         "raw_asr_text": text, "timestamp_source": "chunk_core_approximate",
                         "speaker_ids": speakers, "speaker_status": "assigned", "flags": []})
        cursor = part["sample_end"]
        previous_speaker = speakers[0]
    if cursor != end:
        return None
    normalize = lambda text: re.sub(r"[^\w\u3400-\u9fff]", "", text, flags=re.UNICODE).lower()
    if normalize("".join(s["raw_asr_text"] for s in segments)) != normalize(main_text):
        return None
    return {"source_event_id": source_event_id, "algorithm_config_sha256": config.digest(),
            "segments": segments, "split_evidence": "independent_nonoverlap_asr_and_stable_acoustic"}


def readable_projection(segment: dict) -> dict:
    """Editing disabled until labeled holdout precision is accepted."""
    return {"source_seg_ids": [segment["segment_id"]], "cleaned_text": segment["raw_asr_text"],
            "edit_ops": [], "cleaner_version": "disabled-pending-A2", "review_flags": []}


def cleanup_candidates(segment: dict) -> list[dict]:
    """Return review-only span hints without editing or deleting raw text.

    These broad hints are not a production disfluency classifier. A2
    human labels must determine false positives before any edit policy exists.
    """
    value = segment["raw_asr_text"]
    candidates = []
    for pattern, kind in ((r"(?<!\w)(?:嗯|呃|啊)(?=[，。！？、\s]|$)", "filler"),
                          (r"(?P<unit>[\u3400-\u9fff]{2,4})(?P=unit)", "possible_repetition")):
        for match in re.finditer(pattern, value):
            candidates.append({"source_seg_id": segment["segment_id"],
                               "start_char": match.start(), "end_char": match.end(),
                               "kind": kind, "state": "experimental_unverified",
                               "applied": False})
    return sorted(candidates, key=lambda item: (item["start_char"], item["end_char"]))


def relation_candidate(before: dict, inserted: dict, after: dict | None = None) -> dict:
    """Preserve provenance and uncertainty; do not infer a relationship from text."""
    ids = [before["segment_id"], inserted["segment_id"]]
    if after is not None:
        ids.append(after["segment_id"])
    return {"relation_id": "relation:" + sha256("|".join(ids).encode()).hexdigest()[:16],
            "algorithm_version": "live.algorithm.a1",
            "anchor_seg_id": ids[0], "inserted_seg_id": ids[1],
            "response_seg_id": ids[2] if len(ids) == 3 else None,
            "type": "unknown", "relation_state": "unknown",
            "adoption_status": "unresolved", "evidence_refs": ids}
