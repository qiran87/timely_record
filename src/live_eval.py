"""A2 paired evaluation of experimental live replay against human annotations.

Requires independent labels for a quality conclusion. A sample replay alone
is never reported as a passed acceptance gate.
"""
from __future__ import annotations

import argparse
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import unicodedata

EVENT_CLASSES = ("backchannel", "completion", "rapid_change", "overlap",
                 "disfluency_or_repair", "code_switch")


def _distance(a: list[str], b: list[str]) -> int:
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(current[-1] + 1, previous[j] + 1,
                               previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def _tokens(value: str, language: str) -> list[str]:
    if language == "zh":
        return re.findall(r"[\u3400-\u9fff0-9]", value.lower())
    if language == "en":
        return re.findall(r"[a-z]+|[0-9]+", value.lower())
    raise ValueError("language must be zh or en")


def eval_units_v1(value: str) -> dict[str, list[str]]:
    """Separate Han CER, Latin WER and numeric spans for mixed speech.

    The legacy ``transcript`` fields remain for existing probe consumers;
    these axes prevent Latin words from disappearing inside a zh evaluation.
    No display transcript is normalized or rewritten.
    """
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return {"han_characters": re.findall(r"[\u3400-\u9fff]", normalized),
            "latin_words": re.findall(r"[a-z]+", normalized),
            "number_spans": re.findall(r"[0-9]+", normalized)}


def _percentile(values: list[float], fraction: float):
    if not values:
        return None
    values = sorted(values)
    value = values[min(len(values)-1, math.ceil(fraction * len(values))-1)]
    return "+Infinity" if math.isinf(value) else value


def _speaker_score(truth: list[dict], predicted: list[dict]) -> dict:
    # The speakers are anonymous within a session. Find the label permutation
    # that maximizes overlapped truth time, then count unknown as an error.
    def truth_ids(item: dict) -> set[str]:
        labels = item.get("speaker_ids")
        if labels is not None:
            if not isinstance(labels, list) or any(not isinstance(value, str) for value in labels):
                raise ValueError("speaker_ids must be a list of anonymous speaker labels")
            return set(labels)
        return {item["speaker_id"]} if item.get("speaker_id") else set()

    true_ids = sorted({label for item in truth for label in truth_ids(item)})
    pred_ids = sorted({i for x in predicted for i in x.get("speaker_ids", [])})
    boundaries = sorted({int(x[k]) for x in truth + predicted
                         for k in ("sample_start", "sample_end")})
    weights = {(p, t): 0 for p in pred_ids for t in true_ids}
    cells = []
    for a, b in zip(boundaries, boundaries[1:]):
        if b <= a:
            continue
        actual = {label for item in truth
                  if item["sample_start"] <= a and item["sample_end"] >= b
                  for label in truth_ids(item)}
        assigned = {p for x in predicted if x["sample_start"] <= a and x["sample_end"] >= b
                    and x.get("speaker_status") in ("assigned", "overlap")
                    for p in x.get("speaker_ids", [])}
        if not actual:
            continue
        cells.append((b-a, actual, assigned))
        for p in assigned:
            for t in actual:
                weights[(p, t)] += b-a

    @lru_cache(None)
    def best(index: int, used: int):
        if index == len(pred_ids):
            return 0, ()
        maximum = best(index+1, used)
        maximum = (maximum[0], (None,) + maximum[1])
        for j, truth_id in enumerate(true_ids):
            if not used & (1 << j):
                next_score, next_map = best(index+1, used | (1 << j))
                candidate = (weights[(pred_ids[index], truth_id)] + next_score,
                             (truth_id,) + next_map)
                if candidate[0] > maximum[0]:
                    maximum = candidate
        return maximum

    mapping = dict(zip(pred_ids, best(0, 0)[1]))
    total = wrong = overlap_total = overlap_wrong = unknown = 0
    for duration, actual, assigned in cells:
        total += duration
        mapped = {mapping[p] for p in assigned if mapping.get(p)}
        if not mapped:
            unknown += duration
        if mapped != actual:
            wrong += duration
            if len(actual) > 1:
                overlap_wrong += duration
        if len(actual) > 1:
            overlap_total += duration
    return {"truth_speech_samples": total, "wrong_or_unknown_samples": wrong,
            "unknown_samples": unknown, "speaker_error_rate": wrong / total if total else None,
            "overlap_samples": overlap_total,
            "overlap_error_rate": overlap_wrong / overlap_total if overlap_total else None,
            "anonymous_label_map": mapping}


def evaluate(report: dict, annotations: dict) -> dict:
    if report.get("schema_version") != "live.probe.v1" or not report.get("experimental"):
        raise ValueError("Expected isolated live.probe.v1 report")
    if report.get("status") != "completed":
        raise ValueError("Failed or incomplete replay cannot be quality-evaluated")
    if report.get("loop_source"):
        raise ValueError("Looped stress replay is not valid for human-truth quality evaluation")
    if annotations.get("schema_version") != "live.annotations.v1":
        raise ValueError("Expected live.annotations.v1")
    if annotations.get("canonical_sample_rate") != 16000:
        raise ValueError("Annotations must use the canonical 16 kHz sample clock")
    if report.get("source_audio_sha256") != annotations.get("source_audio_sha256"):
        raise ValueError("Report and annotations refer to different audio")
    if any(x.get("kind") == "partial" and "text" in x for x in report.get("events", [])):
        raise ValueError("Probe report persisted private preview text")
    truth = annotations.get("segments")
    if not isinstance(truth, list) or not truth:
        raise ValueError("Human transcription segments are required")
    for item in truth:
        if not 0 <= item["sample_start"] < item["sample_end"] or not isinstance(item["text"], str):
            raise ValueError("Invalid annotation segment")
        if item["sample_end"] > report["metrics"]["audio_ms"] * 16 + 16:
            raise ValueError("Annotation exceeds replayed audio")
    predicted = [s for g in report["groups"] for s in g["segments"]]
    transcript = {}
    for language in ("zh", "en"):
        reference = [token for segment in truth for token in _tokens(segment["text"], language)]
        hypothesis = [token for segment in predicted for token in _tokens(segment["raw_asr_text"], language)]
        edits = _distance(reference, hypothesis)
        transcript[language] = {"reference_units": len(reference),
                                "edits": edits,
                                "error_rate": edits / len(reference)
                                if reference else None}
    axes = {}
    for axis in ("han_characters", "latin_words", "number_spans"):
        reference = [token for segment in truth for token in eval_units_v1(segment["text"])[axis]]
        hypothesis = [token for segment in predicted for token in eval_units_v1(segment["raw_asr_text"])[axis]]
        edits = _distance(reference, hypothesis)
        axes[axis] = {"reference_units": len(reference), "edits": edits,
                      "error_rate": edits / len(reference) if reference else None}
    targets = annotations.get("preview_targets", [])
    for target in targets:
        if not 0 <= target["sample_end"] <= report["metrics"]["audio_ms"] * 16 + 16:
            raise ValueError("Preview target exceeds replayed audio")
    shown_times = report["metrics"].get("preview_target_shown_elapsed_ms", [])
    if len(shown_times) != len(targets):
        raise ValueError("Replay must be run with these preview targets for in-memory matching")
    preview_latencies = []
    missed = 0
    for target, shown in zip(targets, shown_times):
        language = target["language"]
        needle = _tokens(target["text"], language)
        if not needle:
            raise ValueError("Empty preview target")
        if shown is None:
            missed += 1
            preview_latencies.append(math.inf)
        else:
            preview_latencies.append(max(0, shown - target["sample_end"] / 16))
    counts = {tag: sum(tag in item.get("tags", []) for item in truth) for tag in EVENT_CLASSES}
    reviewers = annotations.get("independent_reviewers", [])
    eligible = len(set(reviewers)) >= 2 and all(counts[t] >= 20 for t in EVENT_CLASSES)
    return {"schema_version": "live.evaluation.v1", "experimental": True,
            "quality_gate_eligible": eligible,
            "quality_gate_reason": None if eligible else "A2 requires two reviewers and 20 labeled events per class; independent holdout is additionally required for automated-cleaning or relation approval",
            "source_audio_sha256": report["source_audio_sha256"],
            "mode": report["mode"], "truth_segments": len(truth), "event_counts": counts,
            "transcript": transcript,
            "transcript_axes": {"normalization_version": "eval_normalization.v1", **axes},
            "speaker": _speaker_score(truth, predicted),
            "preview": {"targets": len(targets), "missed": missed,
                        "p50_ms": _percentile(preview_latencies, .5),
                        "p95_ms": _percentile(preview_latencies, .95)},
            "final_visible_lag_ms": {"samples": len(report["metrics"]["final_visible_lag_ms"]),
                                     "p50": _percentile(report["metrics"]["final_visible_lag_ms"], .5),
                                     "p95": _percentile(report["metrics"]["final_visible_lag_ms"], .95)},
            "resource": {key: report["metrics"][key] for key in
                         ("max_pcm_samples", "max_input_queue_frames", "nemo_copy_bytes",
                          "nemo_missing_frames", "realtime_factor")}}


def main():
    parser = argparse.ArgumentParser(description="Evaluate live replay with human truth")
    parser.add_argument("report", type=Path)
    parser.add_argument("annotations", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json" or args.output.exists():
        parser.error("--output must be a new .json file")
    result = evaluate(json.loads(args.report.read_text(encoding="utf-8")),
                      json.loads(args.annotations.read_text(encoding="utf-8")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(args.output), "quality_gate_eligible": result["quality_gate_eligible"],
                      "quality_gate_reason": result["quality_gate_reason"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
