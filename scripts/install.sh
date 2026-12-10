#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"

echo "[1/4] Python: $($PYTHON --version)"
if [[ ! -d "$ROOT/.venv" ]]; then
  echo "[2/4] Creating isolated venv at $ROOT/.venv"
  "$PYTHON" -m venv "$ROOT/.venv"
else
  echo "[2/4] Reusing venv at $ROOT/.venv"
fi
PY="$ROOT/.venv/bin/python"
"$PY" -m pip install --upgrade pip >/dev/null
echo "[3/4] Installing pinned core dependencies"
"$PY" -m pip install -r "$ROOT/requirements.txt"

echo "[4/4] Resolving ffmpeg/ffprobe and runtime links"
"$PY" - <<'PY'
from ksk_platform.config import ensure_runtime_dirs, tool_env, resolve_ffmpeg, resolve_ffprobe
ensure_runtime_dirs()
env = tool_env()
print("ffmpeg :", resolve_ffmpeg())
print("ffprobe:", resolve_ffprobe())
PY

"$PY" -m ksk_platform.cli doctor | "$PY" -c "import sys,json; d=json.load(sys.stdin); print('doctor ok:', d.get('ok'))" || true
cat <<EOF

Installed.
  CLI:  $ROOT/scripts/ksk doctor
  MCP:  $ROOT/scripts/ksk-mcp
  Trae: $ROOT/scripts/ksk install-trae --apply   (writes ~/.trae-cn/mcp.json with backup)
  Test: $ROOT/.venv/bin/python tests/test_ksk_video_e2e.py
EOF
