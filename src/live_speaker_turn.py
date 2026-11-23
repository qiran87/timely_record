"""Bounded acoustic turn timeline for explicit ST1 and source-default ST2.

Only frame time, labels and transition reasons leave this module. Activity
probabilities remain in the Nemotron adapter and are never persisted here.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class TurnPolicy:
    speaker_on: float = .55
    speaker_off: float = .35
    margin: float = .20
    candidate_min_ms: int = 80
    confirm_min_ms: int = 160
    max_retro_ms: int = 2500
    max_pending_ms: int = 1500
    gap_reset_ms: int = 40


class SpeakerTurnTracker:
    """Consume each Nemotron frame once; seal labels beyond the retro window."""

    def __init__(self, frame_seconds: float, policy: TurnPolicy = TurnPolicy()):
        if not 0 < frame_seconds <= .1:
            raise ValueError("Invalid speaker frame duration")
        self.frame_samples = round(frame_seconds * 16000)
        self.policy = policy
        self.frames = deque()
        self.stable = None
        self.pending = None
        self.pending_since = None
        self.probe = None
        self.probe_since = None
        self.return_count = 0
        self.last_index = None
        self.counters = {"candidates": 0, "confirmed": 0, "returned": 0,
                         "expired": 0, "gaps": 0, "overlaps": 0}

    def _activity(self, values: tuple[float, ...], vad_speech: bool | None):
        ranked = sorted(enumerate(values), key=lambda item: item[1], reverse=True)
        if not ranked:
            return "unknown", None
        top, second = ranked[0], ranked[1] if len(ranked) > 1 else (-1, 0.)
        if top[1] >= self.policy.speaker_on and second[1] >= self.policy.speaker_on:
            return "overlap", None
        if top[1] >= self.policy.speaker_on and top[1] - second[1] >= self.policy.margin:
            return "strong", top[0] + 1
        if vad_speech is False and top[1] < self.policy.speaker_off:
            return "no_speech", None
        if top[1] >= self.policy.speaker_off and second[1] < self.policy.speaker_off:
            return "soft", top[0] + 1
        return "unknown", None

    def _run(self, frames):
        if not frames:
            return []
        out = []
        for item in frames:
            label = item["label"]
            ids = [f"speaker_{label}"] if isinstance(label, int) else []
            value = {"sample_start": item["index"] * self.frame_samples,
                     "sample_end": (item["index"] + 1) * self.frame_samples,
                     "speaker_status": "assigned" if ids else label,
                     "speaker_ids": ids, "evidence_complete": label not in ("unknown",),
                     "provisional": False, "reason": item["reason"]}
            if (out and out[-1]["sample_end"] == value["sample_start"] and
                all(out[-1][key] == value[key] for key in
                    ("speaker_status", "speaker_ids", "evidence_complete", "reason"))):
                out[-1]["sample_end"] = value["sample_end"]
            else:
                out.append(value)
        return out

    def _seal(self, now_index: int):
        keep = max(1, round(self.policy.max_retro_ms * 16 / self.frame_samples))
        sealed = []
        while self.frames and self.frames[0]["index"] <= now_index - keep:
            sealed.append(self.frames.popleft())
        return self._run(sealed)

    def update(self, index: int, values: tuple[float, ...],
               vad_speech: bool | None = None):
        """Return (sealed runs, candidate events). Unknown is a safe abstention."""
        if index < 0 or not values:
            raise ValueError("Invalid acoustic frame")
        events = []
        if self.last_index is not None and index != self.last_index + 1:
            events.append({"kind": "gap", "sample_start": (self.last_index + 1) * self.frame_samples,
                           "sample_end": index * self.frame_samples})
            self.counters["gaps"] += 1
            self.stable = self.pending = self.pending_since = None
            self.probe = self.probe_since = None
            self.return_count = 0
        self.last_index = index
        kind, speaker = self._activity(values, vad_speech)
        # Once a speaker is confirmed, the existing off threshold is the
        # hysteresis boundary. A .35–.55 frame with the same leading channel
        # is still evidence for that speaker; a competing channel is not.
        label = (speaker if kind in ("strong", "soft") and speaker == self.stable else
                 kind if kind in ("overlap", "no_speech") else "unknown")
        reason = kind
        self.frames.append({"index": index, "label": label, "kind": kind,
                            "candidate": speaker, "reason": reason})
        if kind == "overlap":
            self.counters["overlaps"] += 1
            self.stable = self.pending = self.pending_since = None
            self.probe = self.probe_since = None
            self.return_count = 0
        elif self.stable is None:
            if kind == "strong":
                required = max(1, round(self.policy.confirm_min_ms * 16 / self.frame_samples))
                tail = list(self.frames)[-required:]
                if len(tail) == required and all(f["kind"] == "strong" and f["candidate"] == speaker for f in tail):
                    self.stable = speaker
                    for f in tail:
                        f['label'] = speaker
                        f['reason'] = 'initial_confirmed'
        elif self.pending is None:
            if speaker is not None and speaker != self.stable and kind in ("soft", "strong"):
                if self.probe != speaker:
                    self.probe, self.probe_since = speaker, index
                if ((index - self.probe_since + 1) * self.frame_samples / 16 >=
                        self.policy.candidate_min_ms):
                    self.pending, self.pending_since = speaker, self.probe_since
                    self.probe = self.probe_since = None
                    self.return_count = 0
                    self.counters["candidates"] += 1
                    events.append({"kind": "candidate", "sample_start": self.pending_since * self.frame_samples,
                                   "from": f"speaker_{self.stable}", "to": f"speaker_{speaker}"})
            else:
                self.probe = self.probe_since = None
        else:
            elapsed = (index - self.pending_since + 1) * self.frame_samples / 16
            if kind == "strong" and speaker == self.stable:
                self.return_count += 1
                required = max(1, round(self.policy.confirm_min_ms * 16 / self.frame_samples))
                if self.return_count >= required:
                    self.counters["returned"] += 1
                    events.append({"kind": "returned", "sample_start": index * self.frame_samples})
                    self.pending = self.pending_since = None
                    self.return_count = 0
            elif elapsed > self.policy.max_pending_ms:
                self.counters["expired"] += 1
                events.append({"kind": "expired", "sample_start": index * self.frame_samples})
                self.stable = self.pending = self.pending_since = None
                self.return_count = 0
            elif kind == "strong" and speaker == self.pending:
                self.return_count = 0
                required = max(1, round(self.policy.confirm_min_ms * 16 / self.frame_samples))
                tail = list(self.frames)[-required:]
                if len(tail) == required and all(f["kind"] == "strong" and f["candidate"] == speaker for f in tail):
                    # Backfill only the contiguous successor-supported tail;
                    # old-speaker evidence and ambiguous gaps remain intact.
                    first = index
                    for f in reversed(self.frames):
                        if f["index"] < self.pending_since or f["candidate"] != speaker or f["kind"] not in ("soft", "strong"):
                            break
                        f["label"] = speaker
                        f["reason"] = "confirmed_successor"
                        first = f["index"]
                    self.counters["confirmed"] += 1
                    events.append({"kind": "confirmed", "sample_start": first * self.frame_samples,
                                   "sample_end": (index + 1) * self.frame_samples,
                                   "speaker": f"speaker_{speaker}"})
                    self.stable, self.pending, self.pending_since = speaker, None, None
            else:
                self.return_count = 0
        return self._seal(index), events

    def finish(self):
        result = self._run(self.frames)
        self.frames.clear()
        self.stable = self.pending = self.pending_since = None
        self.probe = self.probe_since = None
        self.return_count = 0
        return result

    def snapshot(self):
        """Current bounded acoustic tail for a copied, asynchronous audio job."""
        return self._run(self.frames)
