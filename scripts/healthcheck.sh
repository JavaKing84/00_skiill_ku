#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
[[ -x "$PY" ]] || { echo "Missing .venv. Run scripts/install.sh first."; exit 1; }
"$PY" -m ksk_platform.cli doctor
"$PY" -m ksk_platform.cli capabilities --domain video >/dev/null
"$PY" -m ksk_platform.cli models
