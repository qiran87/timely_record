"""Render exploratory ASR probes; reference text is not an audio-verified gold set."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import unicodedata

from live_eval import _distance


NORMALIZATION_ID = "unicode_letters_numbers_nfkc_casefold_v2"
REFERENCE_HEADER = re.compile(r"^\[\d{2}:\d{2} - \d{2}:\d{2}\]\s+\S.*$")


def comparable(value: str) -> list[str]:
    """Ignore punctuation/layout, but count letters from *every* script.

    A Cyrillic or other unexpected-script hallucination must not silently
    disappear merely because the reference language is Chinese.
    """
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return [char for char in normalized if unicodedata.category(char)[0] in ("L", "N")]


def reference_text(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    speech = []
    seen_header = False
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if REFERENCE_HEADER.fullmatch(line):
            seen_header = True
        elif line.startswith("[") or not seen_header:
            raise ValueError("Reference must contain timestamped speaker headers and speech lines")
        else:
            speech.append(line)
    if not speech:
        raise ValueError("Reference has no speech lines")
    return "".join(speech)


def transcript_items(report: dict, rolling: bool) -> list[dict]:
    singles = report["whole_spans"]
    if not rolling:
        return singles
    by_start = {x["start_ms"]: x for x in report["rolling_candidates"]}
    selected = []
    i = 0
    while i < len(singles):
        pair = by_start.get(singles[i]["start_ms"])
        if (pair and i + 1 < len(singles) and
                pair["end_ms"] == singles[i + 1]["end_ms"]):
            selected.append(pair)
            i += 2
        else:
            selected.append(singles[i])
            i += 1
    return selected


def percentile(values: list[int], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = round((len(ordered) - 1) * p)
    return ordered[index]


def render(report: dict, reference: str | None, rolling: bool) -> tuple[str, dict]:
    items = transcript_items(report, rolling)
    candidate = "".join(x["text"] for x in items)
    chars = comparable(candidate)
    ref = comparable(reference) if reference is not None else []
    decode = [x["decode_ms"] for x in items]
    metrics = {"model_id": report["model_id"], "strategy": "nearline_pair" if rolling else "whole_span",
               "normalization_id": NORMALIZATION_ID,
               "punctuation_scored": False, "speaker_identity_scored": False,
               "spans": len(items), "p50_decode_ms": percentile(decode, .5),
               "p95_decode_ms": percentile(decode, .95),
               "max_decode_ms": max(decode, default=None),
               "sum_selected_decode_ms": sum(decode),
               "reference_distance": _distance(ref, chars) if ref else None,
               "reference_length": len(ref),
               "candidate_length": len(chars),
               "candidate_punctuation_marks_ignored": sum(
                   unicodedata.category(char).startswith("P") for char in candidate),
               "reference_punctuation_marks_ignored": sum(
                   unicodedata.category(char).startswith("P") for char in reference) if reference else None,
               "reference_error_ratio": round(_distance(ref, chars) / len(ref), 4) if ref else None}
    lines = ["# 实验性逐段转写", "", f"模型：`{report['model_id']}`；策略：`{metrics['strategy']}`。",
             "", "此文件只用于离线回放对照；没有说话人归属或正式稿发布资格。", ""]
    for item in items:
        lines.append(f"- [{item['start_ms']/1000:.2f}–{item['end_ms']/1000:.2f} 秒] "
                     f"({item['decode_ms']/1000:.3f} 秒解码) {item['text']}")
    lines.append("")
    return "\n".join(lines), metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reports", nargs="+", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    reference = reference_text(args.reference) if args.reference else None
    metrics = []
    for path in args.reports:
        report = json.loads(path.read_text(encoding="utf-8"))
        for rolling in (False, True):
            if rolling and not report["rolling_candidates"]:
                continue
            markdown, row = render(report, reference, rolling)
            name = f"meeting_transcript.{report['model_id']}.{'rolling' if rolling else 'whole'}.experimental.md"
            (args.output_dir / name).write_text(markdown, encoding="utf-8")
            metrics.append(row)
    (args.output_dir / "comparison_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
