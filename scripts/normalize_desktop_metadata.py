#!/usr/bin/env python3
"""Move stale conda dist-info after pip replaces a conda Python package.

Pip may replace package code but leave conda's old dist-info directory behind.
Importlib can then report the old version, causing a false pip check failure.
Only duplicate metadata with a matching pinned replacement is moved aside.
"""
from __future__ import annotations

import importlib.metadata as metadata
import sysconfig
from pathlib import Path

from packaging.utils import canonicalize_name


ROOT = Path(__file__).resolve().parents[1]
pins = {}
for line in (ROOT / "config/requirements-desktop-pypi-candidate.lock").read_text().splitlines():
    if "==" in line and not line.startswith("#"):
        name, version = line.split("==", 1)
        pins[canonicalize_name(name)] = version

site = Path(sysconfig.get_paths()["purelib"])
archive = ROOT / "deps_store/desktop-python/stale-metadata"
for path in site.glob("*.dist-info"):
    try:
        info = metadata.PathDistribution(path)
        name = canonicalize_name(info.metadata["Name"])
        version = info.version
    except (KeyError, ValueError):
        continue
    desired = pins.get(name)
    if desired is None or version == desired:
        continue
    replacement = [candidate for candidate in site.glob("*.dist-info")
                   if candidate != path and canonicalize_name(metadata.PathDistribution(candidate).metadata["Name"]) == name
                   and metadata.PathDistribution(candidate).version == desired]
    if not replacement:
        raise SystemExit(f"Refusing to move {path}: pinned replacement {name}=={desired} missing")
    archive.mkdir(parents=True, exist_ok=True)
    destination = archive / path.name
    if destination.exists():
        raise SystemExit(f"Stale metadata archive already contains {destination}")
    path.rename(destination)
    print(f"moved stale metadata: {path.name}")
