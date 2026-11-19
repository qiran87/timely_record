"""Strict source indexing and evidence checks for isolated A2 experiments.

These checks establish provenance, not whether a model's claim is true.
They never modify the live journal or the three published documents.
"""
from __future__ import annotations

from hashlib import sha256
import json
import re

KINDS = frozenset(("assertion", "opinion", "example", "proposal", "decision",
                   "commitment", "risk", "question", "correction"))
POLARITIES = frozenset(("positive", "negative", "mixed", "unknown"))
MODALITIES = frozenset(("asserted", "possible", "conditional", "question", "unknown"))
SECTIONS = ("abstract", "topics", "decisions", "action_items", "risks", "open_questions")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def canonical_hash(value: dict) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def build_source_index(source: dict, ref_map: dict[str, dict]) -> dict:
    """One immutable unit per confirmed source segment, preserving run identity."""
    text_hash = source.get("input_sha256")
    if not isinstance(text_hash, str) or not HEX64.fullmatch(text_hash):
        raise ValueError("Invalid frozen text input hash")
    units = {}
    for segment in source.get("segments", []):
        internal_id = segment["id"]
        ref = ref_map.get(internal_id)
        raw = segment.get("text")
        if (not isinstance(raw, str) or not raw.strip() or not isinstance(ref, dict) or
                not isinstance(ref.get("session_id"), str) or
                not isinstance(ref.get("segment_id"), str)):
            raise ValueError("Incomplete frozen source mapping")
        raw_hash = sha256(raw.encode("utf-8")).hexdigest()
        identity = {"text_input_hash": text_hash, "session_id": ref["session_id"],
                    "segment_id": ref["segment_id"], "raw_text_sha256": raw_hash,
                    "char_start": 0, "char_end": len(raw)}
        unit_id = canonical_hash(identity)
        if unit_id in units:
            raise ValueError("Duplicate source unit identity")
        units[unit_id] = {"unit_id": unit_id, "text": raw,
                          "source_hash": raw_hash, "internal_segment_id": internal_id,
                          "session_id": ref["session_id"], "segment_id": ref["segment_id"],
                          "speaker_status": segment["speaker_status"],
                          "speaker_ids": segment["speaker_ids"],
                          "start_ms": segment["start_ms"], "end_ms": segment["end_ms"],
                          "role": "target"}
    if not units:
        raise ValueError("A2 requires nonempty confirmed source")
    return units


def validate_candidate(candidate: dict, source_index: dict, allowed_targets: set[str]) -> list[dict]:
    """Reject malformed or shifted quotes; never search for a better offset."""
    if not isinstance(candidate, dict) or set(candidate) != {"items", "lexical_choices"}:
        raise ValueError("A2 candidate must have exactly items and lexical_choices")
    if not isinstance(candidate["items"], list) or not isinstance(candidate["lexical_choices"], list):
        raise ValueError("A2 top-level arrays are required")
    if candidate["lexical_choices"]:
        raise ValueError("Lexical choices require a separately frozen candidate index")
    seen = set()
    checked = []
    required = {"id", "kind", "text", "refs", "polarity", "modality", "condition",
                "owner", "due", "uncertain_slots"}
    for item in candidate["items"]:
        if not isinstance(item, dict) or set(item) != required:
            raise ValueError("A2 item fields are missing or unexpected")
        if (not isinstance(item["id"], str) or not item["id"] or item["id"] in seen or
                item["kind"] not in KINDS or item["polarity"] not in POLARITIES or
                item["modality"] not in MODALITIES or not isinstance(item["text"], str) or
                not item["text"].strip() or not isinstance(item["uncertain_slots"], list) or
                any(not isinstance(x, str) for x in item["uncertain_slots"])):
            raise ValueError("A2 item identity or classification invalid")
        if any(x is not None and not isinstance(x, str) for x in
               (item["condition"], item["owner"], item["due"])):
            raise ValueError("A2 nullable slot invalid")
        seen.add(item["id"])
        refs = item["refs"]
        if not isinstance(refs, list) or not 1 <= len(refs) <= 4:
            raise ValueError("A2 item needs one to four direct refs")
        ids = set()
        for ref in refs:
            if not isinstance(ref, dict) or set(ref) != {
                    "unit_id", "char_start", "char_end", "quote", "source_hash"}:
                raise ValueError("A2 ref fields invalid")
            unit = source_index.get(ref["unit_id"])
            if unit is None or ref["unit_id"] in ids or ref["source_hash"] != unit["source_hash"]:
                raise ValueError("A2 source identity or hash invalid")
            ids.add(ref["unit_id"])
            start, end = ref["char_start"], ref["char_end"]
            if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(unit["text"]) or
                    ref["quote"] != unit["text"][start:end]):
                raise ValueError("A2 quote does not match exact source code-point range")
        if not ids & allowed_targets:
            raise ValueError("A2 item has no target source unit")
        checked.append(item)
    return checked


def project_verified_items(items: list[dict], source_index: dict, language: str) -> tuple[dict, list[dict]]:
    """Conservative *shadow* projection to legacy six arrays and a lineage ledger."""
    try:
        from .timely_record import empty_minutes, validate_minutes
    except ImportError:  # Direct CLI execution from src/
        from timely_record import empty_minutes, validate_minutes

    minutes = empty_minutes(language)
    minutes["status"], minutes["review_required"] = "draft", True
    ledger = []
    source = {"schema_version": "1.0", "segments": []}
    source_by_segment = {}
    for unit in source_index.values():
        sid = unit["internal_segment_id"]
        source_by_segment[sid] = {"id": sid, "text": unit["text"],
                                  "start_ms": unit["start_ms"], "end_ms": unit["end_ms"],
                                  "speaker_ids": unit["speaker_ids"],
                                  "speaker_status": unit["speaker_status"]}
    source["segments"] = list(source_by_segment.values())
    for item in items:
        refs = item["refs"]
        direct = [source_index[ref["unit_id"]]["internal_segment_id"] for ref in refs]
        # A text citation is not acoustic confirmation. High-impact labels stay
        # unresolved unless the cited words contain an explicit generic cue.
        quoted = " ".join(ref["quote"] for ref in refs)
        negated = bool(re.search(r"不同意|未决定|没决定|反对|拒绝|如果|假如|\b(?:not agreed|if|unless)\b", quoted, re.I))
        section = None
        if item["kind"] == "decision":
            if not negated and re.search(r"决定|同意|通过|拍板|\b(?:decided|agreed|approved)\b", quoted, re.I):
                section = "decisions"
        elif item["kind"] == "commitment":
            if not negated and re.search(r"负责|我来|安排|请.{0,15}(做|提交|完成)|\b(?:will|assigned)\b", quoted, re.I):
                section = "action_items"
        elif item["kind"] == "risk":
            section = "risks"
        elif item["kind"] in ("question", "proposal"):
            section = "open_questions"
        elif item["kind"] in ("assertion", "opinion", "correction"):
            section = "topics"
        # Examples are context unless another source establishes a meeting fact.
        fact_id = canonical_hash({"kind": item["kind"], "source_units": sorted(ref["unit_id"] for ref in refs),
                                  "text": item["text"], "polarity": item["polarity"],
                                  "modality": item["modality"]})
        projected_id = None
        if section:
            projected_id = f"claim_{sum(len(minutes[key]) for key in SECTIONS) + 1:04d}"
            claim = {"claim_id": projected_id, "segment_ids": direct}
            if section == "action_items":
                claim.update({"task_texts": {key: item["text"] for key in minutes["languages"]},
                              "owner_text": None, "due_date_text": None, "due_date_iso": None})
            else:
                claim["texts"] = {key: item["text"] for key in minutes["languages"]}
            minutes[section].append(claim)
        ledger.append({"fact_id": fact_id, "source_unit_ids": [ref["unit_id"] for ref in refs],
                       "kind": item["kind"], "projection": section or "unresolved",
                       "projected_claim_id": projected_id,
                       "semantic_support": "not_evaluated"})
    validate_minutes(minutes, source, language)
    return minutes, ledger
