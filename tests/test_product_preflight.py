"""Product model preflight checks the bound file closure, not just names."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from timely_record import DemoError, digest, product_preflight_json, safe_asset_path


class ProductPreflightTests(unittest.TestCase):
    def fixture(self, base):
        engine = base / "engine"
        (engine / "config").mkdir(parents=True)
        binding_path = engine / "config/asset_binding.v1.json"
        binding_path.write_bytes((ROOT / "config/asset_binding.v1.json").read_bytes())
        binding = json.loads(binding_path.read_text())
        model_root = base / "models"
        model_root.mkdir()
        files = []
        for item in binding["logical_assets"]:
            for asset_id in item["required_asset_ids"]:
                relative = item["relative_path"] if item["kind"] == "file" else item["relative_path"] + "/" + asset_id + ".bin"
                path = model_root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                payload = asset_id.encode()
                path.write_bytes(payload)
                files.append({"asset_id": asset_id, "relative_path": relative, "bytes": len(payload),
                              "sha256": hashlib.sha256(payload).hexdigest()})
        asset_manifest = model_root / "asset_manifest.v1.json"
        asset_manifest.write_text(json.dumps({"schema_version": "asset_manifest.v1",
            "config_id": binding["config_id"], "pack_id": binding["pack_id"], "pack_version": "dev-v1",
            "asset_binding_sha256": digest(binding_path), "files": files}))
        runtime = {"schema_version": "runtime_manifest.v1", "protocol_major": 1, "mode": "source",
                   "runtime_root": str(engine), "model_root": str(model_root),
                   "pack_version": "dev-v1", "asset_binding_sha256": digest(binding_path),
                   "asset_manifest_path": str(asset_manifest), "asset_manifest_sha256": digest(asset_manifest)}
        for key in ("core_command", "desktop_worker_command", "speaker_runner_command"):
            runtime[key] = [sys.executable]
        for key in ("ffmpeg_path", "ffprobe_path", "llama_path"):
            runtime[key] = sys.executable
        return runtime, files, model_root

    def test_complete_fixture_ready_and_changed_bytes_not_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, files, root = self.fixture(Path(directory))
            ready = product_preflight_json(runtime)
            self.assertTrue(ready["ready"])
            self.assertEqual(len(ready["asset_states"]), len(files))
            (root / files[0]["relative_path"]).write_bytes(b"corrupt")
            rejected = product_preflight_json(runtime)
            self.assertFalse(rejected["ready"])
            self.assertEqual(rejected["reason_code"], "MODEL_ASSET_SIZE_MISMATCH")

    def test_missing_manifest_is_recoverable_missing_state(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, _, _ = self.fixture(Path(directory))
            runtime["asset_manifest_path"] = str(Path(directory) / "absent.json")
            result = product_preflight_json(runtime)
            self.assertFalse(result["ready"])
            self.assertEqual(result["reason_code"], "ASSET_MANIFEST_MISSING")

    def test_release_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(DemoError):
                safe_asset_path(root, "../outside.gguf", False)


if __name__ == "__main__":
    unittest.main()
