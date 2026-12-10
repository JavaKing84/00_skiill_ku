#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
[[ -x "$PY" ]] || { echo "Missing .venv. Run scripts/install.sh first."; exit 1; }
"$PY" - <<'PY'
from ksk_platform.config import ensure_runtime_dirs, resolve_ffmpeg, resolve_ffprobe, tool_env
ensure_runtime_dirs()
env = tool_env()
print("ffmpeg :", resolve_ffmpeg())
print("ffprobe:", resolve_ffprobe())
print("PATH head:", env["PATH"].split(":", 4)[:3])
PY
