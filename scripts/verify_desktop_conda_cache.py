#!/usr/bin/env python3
"""Verify manually downloaded conda archives against the locked dry-run manifest."""
import hashlib
import json
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "config/desktop-conda-osx64-py311-candidate.json"
CACHES = [ROOT / "deps_store/miniforge3/pkgs", Path.home() / ".mamba/pkgs"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    packages = json.loads(MANIFEST.read_text())["packages"]
    missing = []
    bad = []
    found = 0
    for item in packages:
        filename = unquote(item["url"].rsplit("/", 1)[-1])
        url_path = unquote(item["url"].replace("://", "/", 1))
        candidates = [p for cache in CACHES for p in (cache / filename, cache / url_path)]
        path = next((p for p in candidates if p.is_file()), None)
        if path is None:
            missing.append(filename)
        elif sha256(path) != item["sha256"]:
            bad.append(str(path))
        else:
            found += 1
    print(f"verified={found}/{len(packages)} missing={len(missing)} invalid={len(bad)}")
    for name in missing[:12]:
        print("missing:", name)
    for name in bad[:12]:
        print("invalid:", name)
    return 0 if not missing and not bad else 2


if __name__ == "__main__":
    raise SystemExit(main())
