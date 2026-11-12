"""In-memory preview and final ASR adapters for the live experiment."""
from __future__ import annotations

from pathlib import Path


class LiveASRError(RuntimeError):
    pass


class ParaformerPreview:
    def __init__(self, model_dir: Path, threads: int = 1):
        import sherpa_onnx
        required = [model_dir / name for name in ("tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx")]
        if not all(path.is_file() for path in required):
            raise LiveASRError("Streaming Paraformer assets are missing")
        self.recognizer = sherpa_onnx.OnlineRecognizer.from_paraformer(
            tokens=str(required[0]), encoder=str(required[1]), decoder=str(required[2]),
            num_threads=threads, sample_rate=16000, enable_endpoint_detection=False,
            provider="cpu")
        self.stream = self.recognizer.create_stream()

    def push(self, samples) -> str:
        import numpy as np
        data = np.ascontiguousarray(samples, dtype=np.float32)
        self.stream.accept_waveform(16000, data)
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)
        return self.recognizer.get_result(self.stream).strip()

    def end_segment(self):
        self.stream.input_finished()
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)
        text = self.recognizer.get_result(self.stream).strip()
        self.stream = self.recognizer.create_stream()
        return text

    def close(self):
        self.stream = None
        self.recognizer = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class SenseVoiceFinal:
    def __init__(self, model: Path, tokens: Path, threads: int = 1):
        import sherpa_onnx
        if not model.is_file() or not tokens.is_file():
            raise LiveASRError("SenseVoice assets are missing")
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model), tokens=str(tokens), num_threads=threads,
            sample_rate=16000, use_itn=True, provider="cpu")

    def decode(self, samples) -> str:
        import numpy as np
        data = np.ascontiguousarray(samples, dtype=np.float32)
        if len(data) == 0 or len(data) > 8 * 16000:
            raise LiveASRError("Final ASR segment exceeds the 8 second limit")
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, data)
        self.recognizer.decode_stream(stream)
        return stream.result.text.strip()

    def close(self):
        self.recognizer = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
