"""In-memory preview and final ASR adapters for the live experiment."""
from __future__ import annotations

from pathlib import Path
import unicodedata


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

    def reset_stream(self):
        """Keep the recognizer loaded while discarding a prior capture's tokens."""
        self.stream = self.recognizer.create_stream()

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

    def _recognize(self, samples):
        import numpy as np
        data = np.ascontiguousarray(samples, dtype=np.float32)
        if len(data) == 0 or len(data) > 8 * 16000:
            raise LiveASRError("Final ASR segment exceeds the 8 second limit")
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, data)
        self.recognizer.decode_stream(stream)
        return stream.result, len(data)

    def decode(self, samples) -> str:
        result, _ = self._recognize(samples)
        return result.text.strip()

    def decode_timed(self, samples) -> tuple[str, list[dict]]:
        """Reuse the formal ASR pass's acoustic token onsets when available.

        The next onset only bounds a token's end; long pauses are capped so
        they cannot become confident speech evidence. Invalid or mismatched
        token streams are left for the caller's explicit abstention path.
        """
        result, sample_count = self._recognize(samples)
        text = result.text.strip()
        raw_tokens, stamps = list(result.tokens), list(result.timestamps)
        if len(raw_tokens) != len(stamps):
            return text, []
        lexical = []
        for token, stamp in zip(raw_tokens, stamps):
            value = ''.join(char for char in token
                            if unicodedata.category(char)[0] not in ('P', 'S', 'Z', 'C'))
            if not value:
                continue
            if not isinstance(stamp, (float, int)) or not 0 <= stamp <= sample_count / 16000:
                return text, []
            lexical.append((value, round(stamp * 16000)))
        if not lexical or any(b[1] < a[1] for a, b in zip(lexical, lexical[1:])):
            return text, []
        # SenseVoice may emit multiple characters at the same acoustic onset.
        # They have no separable time evidence, so align them as one unit rather
        # than publishing a zero-duration word with a spurious unknown label.
        grouped = []
        for value, start in lexical:
            if grouped and grouped[-1][1] == start:
                grouped[-1] = (grouped[-1][0] + value, start)
            else:
                grouped.append((value, start))
        tokens = []
        for index, (value, start) in enumerate(grouped):
            following = grouped[index + 1][1] if index + 1 < len(grouped) else sample_count
            tokens.append({'text': value, 'sample_start': start,
                           'sample_end': max(start, min(following, start + 400 * 16))})
        return text, tokens

    def close(self):
        self.recognizer = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
