#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/deps_store/desktop-python/bin/python"
WHEELS="$ROOT/deps_store/wheelhouse/desktop-py311"
"$PY" "$ROOT/scripts/download_desktop_wheels.py" --verify-only
"$PY" -m pip install --no-index --no-deps --find-links "$WHEELS" \
  -r "$ROOT/config/requirements-desktop-pypi-candidate.lock"
"$PY" "$ROOT/scripts/normalize_desktop_metadata.py"
"$PY" -m pip check
"$PY" -c 'import torch, torchaudio, torchcodec, qwen_asr, pyannote.audio; print("desktop Python imports passed", torch.__version__)'
