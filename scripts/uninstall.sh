#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PURGE=0
for arg in "$@"; do
  [[ "$arg" == "--purge" ]] && PURGE=1
done

echo "This removes the isolated venv at $ROOT/.venv"
if [[ "$PURGE" == "1" ]]; then
  echo "and the runtime DB/cache at $ROOT/.ksk (workflows, analyzed caches, rendered media)."
else
  echo "Runtime DB/cache is kept. Re-run with --purge to delete it."
fi
read -r -p "Continue? [y/N] " ans
[[ "$ans" == "y" || "$ans" == "Y" ]] || { echo "Cancelled"; exit 1; }

rm -rf "$ROOT/.venv"
if [[ "$PURGE" == "1" ]]; then
  rm -rf "$ROOT/.ksk"
fi
echo "Uninstalled. Source files and reports are untouched."
