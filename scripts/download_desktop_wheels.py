#!/usr/bin/env python3
"""Manual, resumable download and verification of the pinned desktop PyPI wheels."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "config/desktop-pypi-wheel-manifest.json"
WHEELHOUSE = ROOT / "deps_store/wheelhouse/desktop-py311"


def sha256(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def valid(path: Path, item: dict) -> bool:
    return path.is_file() and path.stat().st_size == item["size"] and sha256(path) == item["sha256"]


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--verify-only", action="store_true", help="Check cache without network access")
    args = p.parse_args()
    items = json.loads(MANIFEST.read_text())["wheels"]
    WHEELHOUSE.mkdir(parents=True, exist_ok=True)
    failures = []
    for i, item in enumerate(items, 1):
        name = item["filename"]
        if Path(name).name != name:
            sys.exit(f"Unsafe filename in manifest: {name}")
        path = WHEELHOUSE / name
        if valid(path, item):
            print(f"[{i}/{len(items)}] OK {name}", flush=True)
            continue
        if args.verify_only:
            failures.append(name)
            continue
        partial = path.with_name(name + ".part")
        if path.exists():
            path.replace(partial)
        if partial.exists() and partial.stat().st_size >= item["size"] and not valid(partial, item):
            partial.unlink()
        print(f"[{i}/{len(items)}] Downloading {name}", flush=True)
        options = ["curl", "--fail", "--location", "--retry", "5",
                   "--retry-all-errors", "--continue-at", "-",
                   "--output", str(partial), item["url"]]
        result = subprocess.run(options)
        if result.returncode and partial.exists():
            partial.unlink()
            result = subprocess.run(options)
        if result.returncode or not valid(partial, item):
            failures.append(name)
            print(f"ERROR: failed download or SHA256 mismatch: {name}", file=sys.stderr)
            continue
        partial.replace(path)
    if failures:
        print(f"missing_or_invalid={len(failures)} of {len(items)}", file=sys.stderr)
        print("\n".join(failures), file=sys.stderr)
        return 1
    print(f"verified={len(items)}/{len(items)} wheelhouse={WHEELHOUSE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
