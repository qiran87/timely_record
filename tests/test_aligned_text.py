import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from desktop_inference import split_aligned_text  # noqa: E402


class AlignedTextTests(unittest.TestCase):
    def test_punctuation_split_keeps_exact_chinese_source(self):
        text = "团队决定。下一步讨论。"
        letters = "团队决定下一步讨论"
        tokens = [SimpleNamespace(text=letter, start_time=i * 0.3,
                                  end_time=i * 0.3 + 0.2) for i, letter in enumerate(letters)]
        result = split_aligned_text(text, tokens, 400, 3000, "chunk_0001")
        self.assertEqual([item["text"] for item in result], ["团队决定。", "下一步讨论。"])
        self.assertEqual("".join(item["text"] for item in result), text)
        self.assertTrue(all(item["start_ms"] < item["end_ms"] for item in result))


if __name__ == "__main__":
    unittest.main()
