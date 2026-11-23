import json
import io
from contextlib import nullcontext
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from vibevoice_candidate import (Geometry, VibeVoiceStream, compute_dtype_label,
                                 parse_chunk, read_pcm_frame, render, run_pcm_stdin)


class FakeModel:
    def init_streaming_state(self, *_args, **_kwargs):
        return {}


class VibeVoiceCandidateTest(unittest.TestCase):
    def test_geometry_comes_from_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "model.safetensors.index.json").write_text(json.dumps({
                "weight_map": {"x": "shard.safetensors"}}))
            (root / "shard.safetensors").write_bytes(b"placeholder")
            (root / "preprocessor_config.json").write_text(json.dumps({
                "target_sample_rate": 24000, "speech_tok_compress_ratio": 3200,
                "chunk_frames": 22, "lookahead_frames": 4}))
            geometry = Geometry.from_checkpoint(root)
            self.assertEqual((geometry.advance, geometry.lookahead, geometry.window),
                             (70400, 12800, 83200))

    def test_input_overlap_and_tail_flush(self):
        geometry = Geometry(10, 20, 5)
        with patch.dict(sys.modules, {"torch": SimpleNamespace(inference_mode=nullcontext)}):
            stream = VibeVoiceStream(FakeModel(), None, geometry)
        windows = []
        def decode(window):
            windows.append(window.copy())
            stream.index += 1
            stream.buffer = stream.buffer[geometry.advance:].copy()
            return {}
        stream._decode = decode
        stream.push(np.arange(12, dtype=np.float32))
        stream.push(np.arange(12, 31, dtype=np.float32))
        stream.finish()
        self.assertEqual(len(windows), 2)
        self.assertEqual(windows[0].tolist(), list(range(25)))
        self.assertEqual(windows[1][:11].tolist(), list(range(20, 31)))
        self.assertEqual(windows[1][11:].tolist(), [0] * 14)

    def test_parse_preserves_untagged_text(self):
        spans, speaker, flags = parse_chunk("Speaker 0:你好 Speaker 1:嗯", None)
        self.assertEqual([s["speaker"] for s in spans], ["speaker_1", "speaker_2"])
        self.assertEqual("".join(s["text"] for s in spans), "你好 嗯")
        self.assertEqual(speaker, "speaker_2")
        self.assertIn("multiple_speakers_in_chunk", flags)

    def test_pcm_frame_requires_explicit_end(self):
        data = np.array([0.25, -0.25], dtype="<f4").tobytes()
        stream = io.BytesIO(struct.pack("<I", len(data)) + data + struct.pack("<I", 0))
        pcm, raw = read_pcm_frame(stream, 24000)
        self.assertEqual(raw, data)
        self.assertEqual(pcm.tolist(), [0.25, -0.25])
        self.assertIsNone(read_pcm_frame(stream, 24000))
        with self.assertRaises(EOFError):
            read_pcm_frame(stream, 24000)

    def test_unexpected_pcm_eof_does_not_publish_transcript(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "result"
            args = SimpleNamespace(output=str(output), context_info=None, max_tokens=32,
                                   quantization="none", seed=0, device="cpu", cpu_dtype="float32")
            payload = np.array([0.1, -0.1], dtype="<f4").tobytes()
            fake_input = SimpleNamespace(buffer=io.BytesIO(struct.pack("<I", len(payload)) + payload))
            runtime = (Path(directory), Path(directory) / "model", Geometry(10, 20, 5),
                       FakeModel(), None, 0.0, None)
            with patch("vibevoice_candidate.load_runtime", return_value=runtime), \
                 patch("vibevoice_candidate.source_commit", return_value="pinned"), \
                 patch.dict(sys.modules, {"torch": SimpleNamespace(inference_mode=nullcontext)}), \
                 patch("sys.stdin", fake_input):
                with self.assertRaisesRegex(ValueError, "PCM_STREAM_INTERRUPTED"):
                    run_pcm_stdin(args)
            self.assertFalse((output / "native" / "meeting_transcript.md").exists())
            self.assertEqual(json.loads((output / "run.json").read_text())["status"], "failed")

    def test_display_merges_only_same_acoustic_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "meeting_transcript.md"
            chunks = [{"target_seconds": [0, 2], "spans": [
                {"speaker": "speaker_1", "status": "assigned", "text": "你",
                 "sample_start": 0, "sample_end": 2000},
                {"speaker": "speaker_1", "status": "assigned", "text": "好",
                 "sample_start": 3000, "sample_end": 5000},
                {"speaker": None, "status": "unknown", "text": "嗯",
                 "sample_start": 5500, "sample_end": 7000},
            ]}]
            render(chunks, output, "测试")
            body = output.read_text()
            self.assertIn("speaker_1：你好", body)
            self.assertIn("说话人待核对：嗯", body)
            self.assertEqual(len([line for line in body.splitlines() if line.startswith("- ")]), 2)

    def test_cpu_dtype_and_render_label(self):
        args = SimpleNamespace(device="cpu", cpu_dtype="bfloat16")
        self.assertEqual(compute_dtype_label(args), "bfloat16")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "meeting_transcript.md"
            render([], output, "测试", compute_dtype=compute_dtype_label(args))
            self.assertIn("未量化 BF16", output.read_text())


if __name__ == "__main__":
    unittest.main()
