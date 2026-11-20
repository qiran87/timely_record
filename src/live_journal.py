"""Durable, audio-free journal for one live capture session.

Only confirmed text and bounded metadata enter this file. A writer syncs each
entry before its caller may publish a `final` or `speaker_revision` event.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

ZERO_HASH = "0" * 64
MAX_ENTRY_BYTES = 128 * 1024
KINDS = {"started", "final", "speaker_revision", "speaker_span_revision",
         "text_revision", "gap", "stopped"}


class JournalError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def canonical(value: object) -> bytes:
    """Canonical form for the constrained journal schema (no floats)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def entry_hash(seq: int, kind: str, payload: dict, previous: str) -> str:
    return hashlib.sha256(canonical({"seq": seq, "kind": kind,
                                     "payload": payload, "prev_hash": previous})).hexdigest()


def read_prefix(path: Path) -> dict:
    """Read only a complete, hash-valid prefix; never skip a damaged line."""
    entries: list[dict] = []
    previous = ZERO_HASH
    damaged = False
    if not path.exists():
        return {"entries": entries, "seq": 0, "hash": previous, "damaged": False}
    with path.open("rb") as source:
        for raw in source:
            if not raw.endswith(b"\n") or len(raw) > MAX_ENTRY_BYTES:
                damaged = True
                break
            try:
                item = json.loads(raw)
                seq = len(entries) + 1
                if (not isinstance(item, dict) or item.get("seq") != seq or
                    item.get("kind") not in KINDS or not isinstance(item.get("payload"), dict) or
                    item.get("prev_hash") != previous or
                    item.get("entry_hash") != entry_hash(seq, item["kind"], item["payload"], previous)):
                    damaged = True
                    break
            except (ValueError, TypeError, UnicodeDecodeError):
                damaged = True
                break
            entries.append(item)
            previous = item["entry_hash"]
    return {"entries": entries, "seq": len(entries), "hash": previous, "damaged": damaged}


class JournalWriter:
    def __init__(self, path: Path):
        self.path = path
        if path.exists():
            raise JournalError("JOURNAL_EXISTS")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.parent.is_symlink():
            raise JournalError("JOURNAL_PATH_INVALID")
        self.file = path.open("xb", buffering=0)
        os.chmod(path, 0o600)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        self.seq = 0
        self.hash = ZERO_HASH
        self.closed = False

    def append(self, kind: str, payload: dict) -> dict:
        if self.closed or kind not in KINDS or not isinstance(payload, dict):
            raise JournalError("JOURNAL_ENTRY_INVALID")
        if any(key in payload for key in ("audio", "pcm", "waveform", "payload_bytes")):
            raise JournalError("AUDIO_PERSISTENCE_FORBIDDEN")
        seq = self.seq + 1
        previous = self.hash
        item = {"seq": seq, "kind": kind, "payload": payload,
                "prev_hash": previous, "entry_hash": entry_hash(seq, kind, payload, previous)}
        raw = canonical(item) + b"\n"
        if len(raw) > MAX_ENTRY_BYTES:
            raise JournalError("JOURNAL_ENTRY_TOO_LARGE")
        self.file.write(raw)
        os.fsync(self.file.fileno())
        self.seq, self.hash = seq, item["entry_hash"]
        return item

    def close(self):
        if not self.closed:
            self.closed = True
            self.file.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
