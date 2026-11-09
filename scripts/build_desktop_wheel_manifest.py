#!/usr/bin/env python3
"""Pick exact Intel macOS wheel URLs from uv's resolved pylock file."""
from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlparse

from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename


ROOT = Path(__file__).resolve().parents[1]
lock = tomllib.loads((ROOT / "config/pylock.desktop.toml").read_text())
rank = {tag: i for i, tag in enumerate(sys_tags())}
base = json.loads((ROOT / "config/desktop-base-pip-provided.json").read_text())["packages"]
base = {canonicalize_name(name): version for name, version in base.items()}
chosen = []
unavailable = []
for package in lock["packages"]:
    name = canonicalize_name(package["name"])
    version = package["version"]
    if name in {"torch", "torchaudio", "torchcodec"} or base.get(name) == version:
        continue
    candidates = []
    for wheel in package.get("wheels", []):
        filename = Path(urlparse(wheel["url"]).path).name
        _, _, _, tags = parse_wheel_filename(filename)
        score = min((rank[tag] for tag in tags if tag in rank), default=None)
        if score is not None:
            candidates.append((score, filename, wheel))
    if not candidates:
        unavailable.append(f"{name}=={version}")
        continue
    _, filename, wheel = min(candidates, key=lambda x: x[0])
    chosen.append({"name": name, "version": version, "filename": filename,
                   "url": wheel["url"], "size": wheel["size"],
                   "sha256": wheel["hashes"]["sha256"]})
if unavailable:
    sys.exit("No compatible wheel: " + ", ".join(unavailable))
manifest = {"schema_version": "1.0", "target": "macos-x86_64-cp311", "wheels": chosen,
            "total_bytes": sum(x["size"] for x in chosen)}
out = ROOT / "config/desktop-pypi-wheel-manifest.json"
out.write_text(json.dumps(manifest, indent=2) + "\n")
print(f"wheels={len(chosen)} total_mib={manifest['total_bytes'] / 1048576:.1f} manifest={out}")
print("largest:")
for x in sorted(chosen, key=lambda x: -x["size"])[:15]:
    print(f"  {x['size'] / 1048576:7.1f} MiB  {x['filename']}")
