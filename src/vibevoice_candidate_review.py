"""Paired acoustic review of saved VibeVoice chunks; no model text is rewritten.

Selective mode aligns only risky recent chunks. ST2 mode aligns all chunks,
attributes words using the existing Nemotron tracker, and permits the existing
foreground gate on overlap words. A failed alignment always leaves native text.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import time
import unicodedata

import numpy as np

from live_aligner_client import LiveAlignerClient
from live_foreground_review import PyannoteForegroundClient, propose_foreground_spans
from live_nemotron import LiveNemotron
from live_speaker_turn import SpeakerTurnTracker
from live_word_attribution import attribute_words
from vibevoice_candidate import render


def overlap(a, b, c, d):
    return max(0, min(b, d) - max(a, c))


def acoustic_timeline(pcm, library: Path, model: Path):
    runs = []
    started = time.monotonic()
    with LiveNemotron(library, model) as nemo:
        tracker = SpeakerTurnTracker(nemo.frame_seconds)
        def consume(frames):
            for index, values in frames:
                sealed, _ = tracker.update(index, values)
                runs.extend(sealed)
        for pos in range(0, len(pcm), 16000):
            nemo.push(pcm[pos:pos + 16000])
            missing, frames = nemo.poll()
            if missing:
                raise ValueError("NEMO_AUDIO_GAP")
            consume(frames)
        missing, frames = nemo.finish()
        if missing:
            raise ValueError("NEMO_AUDIO_GAP")
        consume(frames)
        runs.extend(tracker.finish())
    return runs, time.monotonic() - started


def native_speaker_map(chunks, runs):
    """Map anonymous native IDs only through long unambiguous acoustic support."""
    votes = defaultdict(lambda: defaultdict(int))
    for chunk in chunks:
        if len(chunk["spans"]) != 1 or not chunk["spans"][0]["speaker"]:
            continue
        a, b = (round(s * 16000) for s in chunk["target_seconds"])
        if b - a < 16000:
            continue
        native = chunk["spans"][0]["speaker"]
        for run in runs:
            if run["speaker_status"] == "assigned" and run.get("evidence_complete"):
                votes[native][run["speaker_ids"][0]] += overlap(a, b, run["sample_start"], run["sample_end"])
    mapping = {}
    for native, owners in votes.items():
        ranked = sorted(owners.items(), key=lambda pair: pair[1], reverse=True)
        if ranked[0][1] >= 16000 and (len(ranked) == 1 or ranked[0][1] >= 2 * ranked[1][1]):
            mapping[native] = ranked[0][0]
    inverse = defaultdict(list)
    for native, owner in mapping.items():
        inverse[owner].append(native)
    return {native: owner for native, owner in mapping.items() if len(inverse[owner]) == 1}


def chunk_risk(chunk, previous, runs, mapping):
    a, b = (round(s * 16000) for s in chunk["target_seconds"])
    reasons = [flag for flag in chunk["flags"] if flag != "speaker_carried"]
    if len({span["speaker"] for span in chunk["spans"]}) > 1:
        reasons.append("native_speaker_change_inside_chunk")
    if previous and previous["spans"] and chunk["spans"]:
        if previous["spans"][-1]["speaker"] != chunk["spans"][0]["speaker"]:
            reasons.append("native_speaker_change")
        left = previous["spans"][-1]["text"].strip()
        right = chunk["spans"][0]["text"].strip()
        if len(left) >= 2 and len(right) >= 2 and left[-2:] == right[:2]:
            reasons.append("possible_boundary_repeat")
    native = chunk["spans"][0]["speaker"] if len(chunk["spans"]) == 1 else None
    support = defaultdict(int)
    overlap_samples = 0
    for run in runs:
        n = overlap(a, b, run["sample_start"], run["sample_end"])
        if run["speaker_status"] == "assigned" and run.get("evidence_complete"):
            support[run["speaker_ids"][0]] += n
        elif run["speaker_status"] == "overlap":
            overlap_samples += n
    if overlap_samples >= 80 * 16:
        reasons.append("acoustic_overlap")
    if native and native in mapping and support:
        best = max(support, key=support.get)
        if best != mapping[native] and support[best] >= max(16000, .7 * (b - a)):
            reasons.append("native_acoustic_disagreement")
    return sorted(set(reasons))


def select_risky_chunks(chunks, risks, max_per_minute: int):
    """Keep distinct slots for short replies, acoustic overlap, and other risk."""
    selected = []
    budget = defaultdict(int)
    category_budget = defaultdict(lambda: defaultdict(int))
    limits = {"short_reply": 1, "overlap": 1, "general": max(0, max_per_minute - 2)}
    if max_per_minute < 3:
        limits = {"short_reply": 1, "overlap": max(0, max_per_minute - 1), "general": 0}
    for chunk, reasons in zip(chunks, risks):
        minute = int(chunk["target_seconds"][0] // 60)
        if not reasons or budget[minute] >= max_per_minute:
            continue
        def lexical_size(value):
            return sum(unicodedata.category(char)[0] not in ("P", "S", "Z", "C")
                       for char in value)
        internal_short = (len(chunk["spans"]) > 1 and
                          any(0 < lexical_size(span["text"]) <= 4
                              for span in chunk["spans"][1:]))
        boundary_short = ("native_speaker_change" in reasons and
                          len(chunk["spans"]) == 1 and
                          0 < lexical_size(chunk["spans"][0]["text"]) <= 4)
        categories = []
        if internal_short or boundary_short:
            categories.append("short_reply")
        if "acoustic_overlap" in reasons or "multiple_speakers_in_chunk" in reasons:
            categories.append("overlap")
        categories.append("general")
        for category in categories:
            if category_budget[minute][category] < limits[category]:
                selected.append(chunk["chunk_index"])
                budget[minute] += 1
                category_budget[minute][category] += 1
                break
    return selected


def mapped_native_chunks(chunks, mapping):
    result = []
    for item in chunks:
        spans = [{**s, "speaker": mapping.get(s["speaker"],
                  "vibe_" + s["speaker"] if s["speaker"] else None)}
                 for s in item["spans"]]
        result.append({**item, "spans": spans})
    return result


def align_chunk(client, chunk, pcm, runs):
    text = "".join(span["text"] for span in chunk["spans"])
    if not text.strip():
        return []
    a, b = (round(s * 16000) for s in chunk["target_seconds"])
    if b <= a or b > len(pcm):
        raise ValueError("ALIGNMENT_UNRELIABLE")
    tokens = client.align(pcm[a:b], text, a)
    if any(not isinstance(t.get("sample_start"), int) or
           not isinstance(t.get("sample_end"), int) or
           not a <= t["sample_start"] <= t["sample_end"] <= b for t in tokens):
        raise ValueError("ALIGNMENT_OUT_OF_BOUNDS")
    return attribute_words(text, tokens, runs, merge=False,
                           group_short_asr_tokens=True)


def word_chunk(chunk, words):
    text = "".join(span["text"] for span in chunk["spans"])
    raw = text.encode("utf-8")
    spans = []
    for word in words:
        owner = word["speaker_ids"][0] if word["speaker_status"] == "assigned" else None
        piece = {"speaker": owner, "text": raw[word["char_byte_start"]:word["char_byte_end"]].decode("utf-8"),
                 "sample_start": word["canonical_sample_start"],
                 "sample_end": word["canonical_sample_end"],
                 "status": word["speaker_status"]}
        if (spans and spans[-1]["speaker"] == piece["speaker"] and
                spans[-1]["status"] == piece["status"] and
                0 <= piece["sample_start"] - spans[-1]["sample_end"] <= 1600):
            spans[-1]["text"] += piece["text"]
            spans[-1]["sample_end"] = piece["sample_end"]
        else:
            spans.append(piece)
    if "".join(s["text"] for s in spans) != text:
        raise ValueError("TEXT_NOT_CONSERVED")
    return {**chunk, "spans": spans}


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare selective review and ST2 against saved native chunks")
    parser.add_argument("--run", required=True, help="Directory from vibevoice_candidate.py")
    parser.add_argument("--audio", required=True)
    parser.add_argument("--nemo-library", required=True)
    parser.add_argument("--nemo-model", required=True)
    parser.add_argument("--desktop-python", required=True)
    parser.add_argument("--aligner-model", required=True)
    parser.add_argument("--foreground-model", required=True)
    parser.add_argument("--ffmpeg-bin", help="Explicit local FFmpeg binary")
    parser.add_argument("--mode", choices=("selective", "st2", "both"), required=True)
    parser.add_argument("--max-selective-per-minute", type=int, default=3)
    parser.add_argument("--max-foreground-per-minute", type=int, default=3)
    args = parser.parse_args()
    total_started = time.monotonic()
    run = Path(args.run).resolve()
    meta = json.loads((run / "run.json").read_text())
    if meta.get("status") != "completed":
        raise ValueError("NATIVE_RUN_NOT_COMPLETE")
    audio_path = Path(args.audio).resolve()
    if sha256(audio_path.read_bytes()).hexdigest() != meta["audio_sha256"]:
        raise ValueError("AUDIO_HASH_MISMATCH")
    chunks = [json.loads(line) for line in (run / "chunks.jsonl").read_text().splitlines()]
    if len(chunks) != meta["chunk_count"]:
        raise ValueError("CHUNK_COUNT_MISMATCH")
    # Both paths decode s16 PCM with ffmpeg's resampler and a single audio clock.
    import subprocess
    ffmpeg = Path(args.ffmpeg_bin).resolve() if args.ffmpeg_bin else Path(args.desktop_python).resolve().parent / "ffmpeg"
    if not ffmpeg.is_file():
        raise ValueError("ENGINE_MISSING")
    native = subprocess.run([str(ffmpeg), "-v", "error", "-nostdin", "-i", str(audio_path),
                             "-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le",
                             "-ar", "16000", "pipe:1"],
                            check=True, capture_output=True).stdout
    pcm = np.frombuffer(native, dtype="<i2").astype(np.float32) / 32768.0
    pcm = pcm[:round(meta["audio_seconds"] * 16000)]
    nemo_model = Path(args.nemo_model).resolve()
    nemo_sha = sha256(nemo_model.read_bytes()).hexdigest()
    cache_path = run / "acoustic_runs.v1.json"
    cache = json.loads(cache_path.read_text()) if cache_path.is_file() else None
    cache_hit = bool(cache and cache.get("audio_sha256") == meta["audio_sha256"] and
                     cache.get("nemo_model_sha256") == nemo_sha and
                     cache.get("sample_count") == len(pcm))
    if cache_hit:
        runs, nemo_seconds = cache["runs"], cache["compute_seconds"]
    else:
        runs, nemo_seconds = acoustic_timeline(pcm, Path(args.nemo_library), nemo_model)
        cache_path.write_text(json.dumps({"schema_version": "vibevoice.acoustic_runs.v1",
            "audio_sha256": meta["audio_sha256"], "nemo_model_sha256": nemo_sha,
            "sample_count": len(pcm), "compute_seconds": round(nemo_seconds, 3),
            "runs": runs}, ensure_ascii=False) + "\n")
    mapping = native_speaker_map(chunks, runs)
    risks = [chunk_risk(c, chunks[i - 1] if i else None, runs, mapping)
             for i, c in enumerate(chunks)]
    selected = select_risky_chunks(chunks, risks, args.max_selective_per_minute)
    review = {"schema_version": "vibevoice.review.v1", "mapping": mapping,
              "risk": [{"chunk_index": c["chunk_index"], "reasons": r,
                        "selected": c["chunk_index"] in selected}
                       for c, r in zip(chunks, risks)],
              "nemo_seconds": round(nemo_seconds, 3), "nemo_cache_hit": cache_hit,
              "selective": [], "st2": []}
    native_mapped = mapped_native_chunks(chunks, mapping)
    selective = list(native_mapped)
    st2 = list(native_mapped)
    command = [str(Path(args.desktop_python).resolve()), str(Path(__file__).with_name("desktop_inference.py"))]
    align_started = time.monotonic()
    aligner = LiveAlignerClient(command, Path(args.aligner_model).resolve())
    try:
        aligned = {}
        ordered_chunks = ([chunks[i] for i in selected] +
                          ([c for c in chunks if c["chunk_index"] not in selected]
                           if args.mode in ("st2", "both") else []))
        selective_started = time.monotonic()
        for position, chunk in enumerate(ordered_chunks):
            if not chunk["spans"]:
                continue
            try:
                words = align_chunk(aligner, chunk, pcm, runs)
                if words:
                    aligned[chunk["chunk_index"]] = words
            except Exception as error:
                review["st2"].append({"chunk_index": chunk["chunk_index"],
                                      "result": "alignment_abstained", "error": type(error).__name__})
            if position == len(selected) - 1:
                review["selective_align_seconds"] = round(time.monotonic() - selective_started, 3)
        review["align_seconds"] = round(time.monotonic() - align_started, 3)
    finally:
        aligner.close()
    with (run / f"alignment_{args.mode}.jsonl").open("w") as handle:
        for index in sorted(aligned):
            handle.write(json.dumps({"chunk_index": index, "words": aligned[index]},
                                    ensure_ascii=False) + "\n")
    # Selective projection only consumes aligned evidence from its limited set.
    if args.mode in ("selective", "both"):
        for i in selected:
            words = aligned.get(i)
            if words:
                selective[i] = word_chunk(chunks[i], words)
                review["selective"].append({"chunk_index": i, "result": "acoustic_words", "word_count": len(words)})
            else:
                review["selective"].append({"chunk_index": i, "result": "native_retained"})
    foreground_budget = defaultdict(int)
    foreground_seconds = 0.0
    foreground = None
    try:
        for chunk in chunks if args.mode in ("st2", "both") else []:
            i = chunk["chunk_index"]
            words = aligned.get(i)
            if not words:
                continue
            if any(word["speaker_status"] == "overlap" for word in words):
                minute = int(chunk["target_seconds"][0] // 60)
                if foreground_budget[minute] < args.max_foreground_per_minute:
                    if foreground is None:
                        begun = time.monotonic()
                        foreground = PyannoteForegroundClient(
                            [str(Path(args.desktop_python).resolve()),
                             str(Path(__file__).with_name("live_foreground_worker.py"))],
                            Path(args.foreground_model).resolve())
                        foreground_seconds += time.monotonic() - begun
                    midpoint = round(sum(chunk["target_seconds"]) / 2 * 16000)
                    start = max(0, min(midpoint - 5 * 16000, len(pcm) - 10 * 16000))
                    end = min(len(pcm), start + 10 * 16000)
                    if end - start >= 16000:
                        begun = time.monotonic()
                        result = foreground.review(pcm[start:end], start)
                        words, count = propose_foreground_spans(words, runs, result["exclusive"])
                        foreground_seconds += time.monotonic() - begun
                        foreground_budget[minute] += 1
                        review["st2"].append({"chunk_index": i, "result": "foreground_reviewed",
                                              "revisions": count})
            st2[i] = word_chunk(chunks[i], words)
    finally:
        if foreground:
            foreground.close()
    review["foreground_seconds"] = round(foreground_seconds, 3)
    outputs = []
    if args.mode in ("selective", "both"):
        outputs.append(("selective_review", selective, "VibeVoice 原生前瞻＋疑难块近期声学复核稿"))
    if args.mode in ("st2", "both"):
        outputs.append(("st2", st2, "VibeVoice＋ST2 字词声学归属稿"))
    for name, projection, title in outputs:
        if any("".join(span["text"] for span in revised["spans"]) !=
               "".join(span["text"] for span in original["spans"])
               for original, revised in zip(chunks, projection)):
            raise ValueError("TEXT_NOT_CONSERVED")
        directory = run / name
        directory.mkdir(exist_ok=True)
        render(projection, directory / "meeting_transcript.md", title,
               quantization=meta.get("quantization", "none"),
               compute_dtype=meta.get("compute_dtype", "float32"))
        with (directory / "projection.jsonl").open("w") as handle:
            for item in projection:
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    review["mode"] = args.mode
    review["total_seconds"] = round(time.monotonic() - total_started, 3)
    review["estimated_cold_seconds"] = round(review["total_seconds"] +
                                             (nemo_seconds if cache_hit else 0), 3)
    (run / f"review_{args.mode}.json").write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"run": str(run), "selected": len(selected),
                      "aligned": len(aligned), "foreground_windows": sum(foreground_budget.values())},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
