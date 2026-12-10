#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests: plugin catalog, health, permissions, dry-run install, conflicts, lock."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.plugin_manager import LOCK_PATH, PluginManager  # noqa: E402


def main() -> int:
    failures = []
    pm = PluginManager()
    plugins = {p["id"]: p for p in pm.list()}
    for required in ("pyyaml", "numpy", "pillow", "pyscenedetect", "ffmpeg-static"):
        if required not in plugins:
            failures.append(f"missing catalog plugin {required}")
            continue
        if not plugins[required]["check"]["ok"]:
            failures.append(f"required plugin not healthy: {required} {plugins[required]['check']}")

    # permission gate: yt-dlp declares network access
    r = pm.install("yt-dlp", dry_run=True, approve=True, allow_permissions=False)
    if r["status"] != "PERMISSION_REQUIRED":
        failures.append(f"permission gate failed: {r}")

    r = pm.install("yt-dlp", dry_run=True, approve=False, allow_permissions=True)
    if r["status"] != "DRY_RUN" or "pip" not in " ".join(r.get("command", [])):
        failures.append(f"dry-run install failed: {r}")
    r = pm.update("yt-dlp", dry_run=True, approve=True, allow_permissions=True)
    if r["status"] != "DRY_RUN" or "--upgrade" not in " ".join(r.get("command", [])):
        failures.append(f"dry-run update failed: {r}")

    # idempotent for installed plugin
    r = pm.install("pyyaml", dry_run=True, approve=True, allow_permissions=True)
    if r["status"] != "ALREADY_INSTALLED":
        failures.append(f"installed plugin not detected: {r}")

    # remote API plugin only produces a config candidate, never a secret
    r = pm.install("deepseek-api", dry_run=True, approve=True, allow_permissions=True)
    if r["status"] != "CONFIG_CANDIDATE":
        failures.append(f"remote plugin policy failed: {r}")
    if "sk-" in json.dumps(r):
        failures.append("possible secret in remote plugin candidate")

    # system plugin refuses automatic sudo
    r = pm.install("ffmpeg-static", dry_run=False, approve=True, allow_permissions=True)
    if r["status"] not in ("ALREADY_INSTALLED", "SYSTEM_INSTALL_REQUIRED"):
        failures.append(f"system install policy failed: {r}")

    conflicts = pm.conflicts()
    if conflicts:
        failures.append(f"unexpected plugin conflicts: {conflicts}")

    lock = pm.lock()
    if "pyyaml" not in lock:
        failures.append("lock file did not record installed plugin")
    if not LOCK_PATH.exists():
        failures.append("lock file not written")

    # health summary must include required plugins
    health = pm.health()
    if not health["ok"]:
        failures.append(f"plugin health failed: {[c for c in health['checks'] if not c['ok']]}")

    if failures:
        print("FAIL", failures)
        return 2
    print(f"PASS test_ksk_plugin_manager: {len(plugins)} catalog entries, "
          "permission gate/dry-run/config-candidate/system-refusal/lock/health")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
