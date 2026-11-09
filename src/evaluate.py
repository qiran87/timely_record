#!/usr/bin/env python3
"""Reference-based local quality metrics; no reference means no quality score."""
import argparse
import itertools
import json
import re
import sys
from pathlib import Path


def normalized(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[\u3000-\u303f\uff00-\uffef]", " ", text)
    text = re.sub(r"[^\w\u3400-\u9fff]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def tokens(text: str, kind: str):
    n = normalized(text)
    if kind == "cer":
        return [c for c in n if not c.isspace()]
    return n.split()


def edits(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            row.append(min(row[-1] + 1, prev[j] + 1, prev[j - 1] + (x != y)))
        prev = row
    return prev[-1]


def asr_metrics(reference: dict, transcript: dict):
    output = {}
    for lang, kind in (("zh", "cer"), ("en", "wer")):
        ref = " ".join(s["text"] for s in reference["segments"] if s.get("language") == lang)
        hyp = " ".join(s["text"] for s in transcript["segments"] if s.get("language") == lang)
        rt, ht = tokens(ref, kind), tokens(hyp, kind)
        output[f"{lang}_{kind}"] = None if not rt else round(edits(rt, ht) / len(rt), 4)
        output[f"{lang}_reference_units"] = len(rt)
    return output


def diarization_metrics(reference: dict, turns: dict, duration_ms: int, collar_ms=250):
    refs = reference.get("speaker_turns", [])
    hyps = turns["turns"]
    ref_ids = sorted({x["speaker_id"] for x in refs})
    hyp_ids = sorted({x["speaker_id"] for x in hyps})
    if not ref_ids:
        return {"der": None, "reason": "No annotated speaker turns"}
    step = 100
    ref_frames, hyp_frames = [], []
    for t in range(0, duration_ms, step):
        if any(min(abs(t - x["start_ms"]), abs(t - x["end_ms"])) < collar_ms for x in refs):
            continue
        ref_frames.append({x["speaker_id"] for x in refs if x["start_ms"] <= t < x["end_ms"]})
        hyp_frames.append({x["speaker_id"] for x in hyps if x["start_ms"] <= t < x["end_ms"]})
    total = sum(len(x) for x in ref_frames)
    if total == 0:
        return {"der": None, "reason": "No reference speech outside collar"}
    if len(hyp_ids) > 7 or len(ref_ids) > 7:
        return {"der": None, "reason": "Speaker mapping cap exceeded"}
    best = None
    for perm in itertools.permutations(ref_ids, min(len(ref_ids), len(hyp_ids))):
        mapping = dict(zip(hyp_ids, perm))
        miss = false = confusion = 0
        for r, h in zip(ref_frames, hyp_frames):
            mapped = {mapping[x] for x in h if x in mapping}
            common = len(r & mapped)
            miss += max(0, len(r) - len(h))
            false += max(0, len(h) - len(r))
            confusion += min(len(r), len(h)) - common
        score = miss + false + confusion
        if best is None or score < best[0]:
            best = (score, miss, false, confusion)
    if best is None:
        miss = total
        best = (miss, miss, 0, 0)
    return {"der": round(best[0] / total, 4), "miss": round(best[1] / total, 4), "false_alarm": round(best[2] / total, 4), "confusion": round(best[3] / total, 4), "collar_ms": collar_ms}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--run-dir")
    p.add_argument("--reference", help="Human annotation JSON; absent means only structural diagnostics")
    p.add_argument("--suite", help="JSON list of {case_id, run_dir, reference} for a multi-recording report")
    p.add_argument("--output")
    args = p.parse_args()
    if args.suite:
        cases = json.loads(Path(args.suite).read_text())
        if not isinstance(cases, list) or not cases:
            p.error("--suite must contain a nonempty JSON array")
        reports = []
        strata = {"zh": set(), "en": set(), "mixed": set()}
        for case in cases:
            if case.get("stratum") not in strata:
                p.error("Each suite case needs stratum=zh|en|mixed")
            strata[case["stratum"]].add(case["case_id"])
            run = Path(case["run_dir"])
            reference = json.loads(Path(case["reference"]).read_text())
            transcript = json.loads((run / "transcript.json").read_text())
            turns = json.loads((run / "speaker_turns.json").read_text())
            reports.append({"case_id": case["case_id"], "run_dir": str(run.resolve()),
                            "asr": asr_metrics(reference, transcript),
                            "diarization": diarization_metrics(reference, turns, transcript["duration_ms"])})
        def avg(values):
            values = [x for x in values if x is not None]
            return None if not values else round(sum(values) / len(values), 4)
        payload = json.dumps({"case_count": len(reports), "stratum_unique_meetings": {k: len(v) for k, v in strata.items()},
                              "sample_count_gate_met": all(len(v) >= 8 for v in strata.values()) and len(set.union(*strata.values())) >= 24,
                              "quality_selection_gate_met": False, "quality_selection_note": "Requires full metric set and blind human fact review",
                              "macro_zh_cer": avg(x["asr"]["zh_cer"] for x in reports),
                              "macro_en_wer": avg(x["asr"]["en_wer"] for x in reports),
                              "macro_der": avg(x["diarization"]["der"] for x in reports),
                              "cases": reports}, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            Path(args.output).write_text(payload)
        print(payload, end="")
        return
    if not args.run_dir:
        p.error("--run-dir or --suite is required")
    run = Path(args.run_dir)
    transcript = json.loads((run / "transcript.json").read_text())
    minutes = json.loads((run / "minutes.json").read_text())
    report = {"run_dir": str(run.resolve()), "reference_available": bool(args.reference), "segment_count": len(transcript["segments"]), "speaker_unknown_count": sum(s["speaker_status"] == "unknown" for s in transcript["segments"]), "minutes_claim_count": sum(len(minutes[k]) for k in ("abstract", "topics", "decisions", "action_items", "risks", "open_questions"))}
    if args.reference:
        reference = json.loads(Path(args.reference).read_text())
        report["asr"] = asr_metrics(reference, transcript)
        report["diarization"] = diarization_metrics(reference, json.loads((run / "speaker_turns.json").read_text()), transcript["duration_ms"])
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(payload)
    print(payload, end="")


if __name__ == "__main__":
    main()
