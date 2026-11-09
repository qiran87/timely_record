#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ ! -x "$ROOT/.venv-demo/bin/python" ]]; then
  echo 'Demo Python missing: create .venv-demo and install requirements-demo.lock from deps_store/wheelhouse/sherpa' >&2
  exit 2
fi
exec "$ROOT/.venv-demo/bin/python" "$ROOT/src/timely_record.py" --setup "$@"
