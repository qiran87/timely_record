"""Bounded, incremental access to the pinned NeMo-Speech.cpp diarization C ABI."""
from __future__ import annotations

import ctypes as c
from pathlib import Path


class DiarizationError(RuntimeError):
    pass


class _ModelConfig(c.Structure):
    _fields_ = [
        ("size", c.c_size_t), ("model_path", c.c_char_p), ("gpu", c.c_int32),
        ("preset", c.c_char_p), ("chunk_frames", c.c_int32),
        ("right_context_frames", c.c_int32), ("left_context_frames", c.c_int32),
        ("fifo_frames", c.c_int32), ("spkcache_frames", c.c_int32),
        ("update_period_frames", c.c_int32),
    ]


def _function(lib, name, result, *arguments):
    fn = getattr(lib, name)
    fn.restype = result
    fn.argtypes = list(arguments)
    return fn


class LiveNemotron:
    """One stream, used serially by its owning thread. Never persists probabilities."""

    def __init__(self, library: Path, model: Path, scratch_limit: int = 16 * 1024 * 1024,
                 right_context_frames: int | None = None):
        if not library.is_file() or not model.is_file():
            raise DiarizationError("NeMo library or model is missing")
        if right_context_frames is not None and right_context_frames not in (1, 2, 4, 8):
            raise DiarizationError("Unsupported right-context geometry")
        self.lib = c.CDLL(str(library))
        self.last_error = _function(self.lib, "nemo_speech_asr_last_error", c.c_char_p)
        self.create = _function(self.lib, "nemo_speech_diar_create", c.c_int, c.POINTER(_ModelConfig), c.POINTER(c.c_void_p))
        self.destroy = _function(self.lib, "nemo_speech_diar_destroy", None, c.c_void_p)
        self.open = _function(self.lib, "nemo_speech_diar_stream_open", c.c_int, c.c_void_p, c.POINTER(c.c_void_p))
        self.push_f32 = _function(self.lib, "nemo_speech_diar_stream_push_f32", c.c_int,
                                  c.c_void_p, c.POINTER(c.c_float), c.c_size_t, c.c_int32)
        self.finish_stream = _function(self.lib, "nemo_speech_diar_stream_finish", c.c_int, c.c_void_p)
        self.close_stream = _function(self.lib, "nemo_speech_diar_stream_close", None, c.c_void_p)
        self.num_speakers = _function(self.lib, "nemo_speech_diar_num_speakers", c.c_int32, c.c_void_p)
        self.seconds_per_frame = _function(self.lib, "nemo_speech_diar_seconds_per_frame", c.c_double, c.c_void_p)
        self.frame_count = _function(self.lib, "nemo_speech_diar_frame_count", c.c_int64, c.c_void_p)
        self.frame_start = _function(self.lib, "nemo_speech_diar_frame_probs_start", c.c_int64, c.c_void_p)
        self.frame_probs = _function(self.lib, "nemo_speech_diar_frame_probs", c.c_int,
                                     c.c_void_p, c.POINTER(c.c_float), c.c_size_t)
        self.model = c.c_void_p()
        self.stream = c.c_void_p()
        self.scratch_limit = scratch_limit
        self.next_frame = 0
        self.copy_bytes = 0
        self.missing_frames = 0
        self._scratch = None
        cfg = _ModelConfig(c.sizeof(_ModelConfig), str(model).encode(), -1, b"v3-streaming",
                           0, right_context_frames or 0, -1, 0, 0, 0)
        try:
            self._check(self.create(c.byref(cfg), c.byref(self.model)))
            self._check(self.open(self.model, c.byref(self.stream)))
            self.speakers = self.num_speakers(self.model)
            self.frame_seconds = self.seconds_per_frame(self.model)
            if not 1 <= self.speakers <= 8 or not 0 < self.frame_seconds <= 0.1:
                raise DiarizationError("Unexpected NeMo frame geometry")
        except BaseException:
            self.close()
            raise

    def _check(self, status: int):
        if status:
            detail = self.last_error()
            raise DiarizationError((detail or b"NeMo C ABI error").decode("utf-8", "replace"))

    def push(self, samples):
        import numpy as np
        data = np.ascontiguousarray(samples, dtype=np.float32)
        if data.ndim != 1:
            raise DiarizationError("Expected mono PCM")
        self._check(self.push_f32(self.stream, data.ctypes.data_as(c.POINTER(c.c_float)), len(data), 16000))

    def reset_stream(self):
        """Start a new capture with the loaded weights but no prior speaker state."""
        if self.stream.value:
            self.close_stream(self.stream)
        self.stream = c.c_void_p()
        self._check(self.open(self.model, c.byref(self.stream)))
        self.next_frame = 0
        self.copy_bytes = 0
        self.missing_frames = 0

    def poll(self) -> tuple[int, list[tuple[int, tuple[float, ...]]]]:
        """Return only new frames, plus number of irretrievably compacted frames."""
        first, end = self.frame_start(self.stream), self.frame_count(self.stream)
        if first < 0 or end < first:
            raise DiarizationError("Invalid NeMo frame window")
        if end <= self.next_frame:
            return 0, []
        missing = max(0, first - self.next_frame)
        self.missing_frames += missing
        floats = (end - first) * self.speakers
        if floats * c.sizeof(c.c_float) > self.scratch_limit:
            raise DiarizationError("NeMo probability copy exceeds scratch limit")
        if self._scratch is None or len(self._scratch) < floats:
            self._scratch = (c.c_float * floats)()
        self._check(self.frame_probs(self.stream, self._scratch, len(self._scratch)))
        self.copy_bytes += floats * c.sizeof(c.c_float)
        start = max(first, self.next_frame)
        frames = [(index, tuple(float(self._scratch[(index - first) * self.speakers + j])
                                for j in range(self.speakers))) for index in range(start, end)]
        self.next_frame = end
        return missing, frames

    def finish(self):
        self._check(self.finish_stream(self.stream))
        return self.poll()

    def close(self):
        if getattr(self, "stream", None) and self.stream.value:
            self.close_stream(self.stream)
            self.stream = c.c_void_p()
        if getattr(self, "model", None) and self.model.value:
            self.destroy(self.model)
            self.model = c.c_void_p()
        self._scratch = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
