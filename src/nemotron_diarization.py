"""Local NeMo-Speech.cpp JSON adapter for the pinned Nemotron 3 GGUF."""
from __future__ import annotations

import json
import math
import os
import subprocess
from pathlib import Path


class NemotronError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def parse_nemo_segments(payload: object, duration_ms: int) -> list[dict]:
    """Convert NVIDIA's {segments:[{start,end,speaker}]} seconds to our ms turns."""
    if not isinstance(payload, dict) or not isinstance(payload.get("segments"), list):
        raise NemotronError("SPEAKER_OUTPUT_INVALID", "NeMo speaker output has no segments array")
    if not isinstance(duration_ms, int) or duration_ms <= 0:
        raise NemotronError("SPEAKER_OUTPUT_INVALID", "Invalid recording duration")
    if len(payload["segments"]) > 100_000:
        raise NemotronError("SPEAKER_OUTPUT_INVALID", "Too many speaker intervals")
    turns = []
    for entry in payload["segments"]:
        if not isinstance(entry, dict):
            raise NemotronError("SPEAKER_OUTPUT_INVALID", "Speaker interval is not an object")
        start, end, speaker = entry.get("start"), entry.get("end"), entry.get("speaker")
        if (isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, (int, float)) or
                not isinstance(end, (int, float)) or not math.isfinite(start) or not math.isfinite(end) or
                isinstance(speaker, bool) or not isinstance(speaker, int) or not 1 <= speaker <= 8):
            raise NemotronError("SPEAKER_OUTPUT_INVALID", "Speaker interval has invalid values")
        start_ms, end_ms = round(start * 1000), round(end * 1000)
        if start_ms < 0 or start_ms >= duration_ms or end_ms <= start_ms or end_ms > duration_ms + 1000:
            raise NemotronError("SPEAKER_OUTPUT_INVALID", "Speaker interval exceeds recording bounds")
        turns.append({"start_ms": start_ms, "end_ms": min(duration_ms, end_ms),
                      "speaker_id": f"speaker_{speaker}"})
    return sorted((turn for turn in turns if turn["end_ms"] > turn["start_ms"]),
                  key=lambda turn: (turn["start_ms"], turn["end_ms"], turn["speaker_id"]))


def run_nemotron(run: Path, runner: Path, model: Path, duration_ms: int,
                 num_speakers: int | None = None) -> dict:
    if num_speakers is not None:
        raise NemotronError("SPEAKER_COUNT_UNSUPPORTED", "Nemotron 3 does not accept a fixed speaker count")
    if not runner.is_file() or not model.is_file():
        raise NemotronError("MODEL_MISSING", "Local Nemotron runner or GGUF is missing")
    audio = run / "canonical.wav"
    if not audio.is_file():
        raise NemotronError("INPUT_INVALID", "Canonical WAV is missing")
    output = run / "raw" / "nemotron-diarization.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    command = [str(runner), "diarize", str(audio), "--model", str(model),
               "--device", "cpu", "--preset", "v3-offline", "--format", "json",
               "--output", str(output)]
    environment = os.environ.copy()
    environment.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "NO_COLOR": "1"})
    try:
        # Do not buffer or persist model diagnostics containing local paths.
        result = subprocess.run(command, cwd=run, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=3600, check=False, env=environment)
    except subprocess.TimeoutExpired as exc:
        raise NemotronError("SPEAKER_TIMEOUT", "Nemotron runner exceeded its time limit") from exc
    except OSError as exc:
        raise NemotronError("SPEAKER_RUNNER_FAILED", "Nemotron runner could not start") from exc
    if result.returncode:
        raise NemotronError("SPEAKER_RUNNER_FAILED", f"Nemotron runner exited {result.returncode}")
    if not output.is_file() or output.stat().st_size > 32 * 1024 * 1024:
        raise NemotronError("SPEAKER_OUTPUT_INVALID", "Nemotron output is missing or oversized")
    try:
        payload = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise NemotronError("SPEAKER_OUTPUT_INVALID", "Nemotron output is not valid JSON") from exc
    turns = parse_nemo_segments(payload, duration_ms)
    return {"schema_version": "1.0", "turns": turns,
            "speaker_count": len({turn["speaker_id"] for turn in turns}),
            "uncertain": False, "num_speakers_hint": None,
            "adapter": "nemo_speech_cpp_nemotron3_q8"}
