#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
[[ -x "$PY" ]] || { echo "Missing .venv. Run scripts/install.sh first."; exit 1; }

if [[ "${1:-}" == "--pull" ]]; then
  echo "[update] git pull --ff-only"
  git -C "$ROOT" pull --ff-only
fi

echo "[update] Python dependencies"
"$PY" -m pip install --upgrade -r "$ROOT/requirements.txt"

echo "[update] Registry + runtime checks"
"$PY" -m ksk_platform.cli doctor >/dev/null
"$PY" tests/test_ksk_registry.py
"$PY" tests/test_ksk_dag.py
"$PY" tests/test_ksk_video_director.py
echo "[update] Done. Video E2E is available via tests/test_ksk_video_e2e.py"
