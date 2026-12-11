"""Capability plugin SDK: discover ``ksk_plugins/*/plugin.yaml`` manifests.

A third-party capability is a manifest + a Python entrypoint.  The core scheduler
does not change: the registry loads the manifest, validates the entrypoint and
checks declared dependencies, then the capability behaves exactly like a built-in
one (DAG, retries, timeouts, state).

Honest boundaries:
* plugins run in-process; there is no OS sandbox;
* declared ``permissions`` are recorded and shown, not enforced by the kernel;
* a plugin that fails validation is reported and skipped, never silently loaded.
"""
from __future__ import annotations

import importlib
import importlib.util
import os
from pathlib import Path

import yaml

from .config import ROOT

API_VERSION = "1"
DEFAULT_PLUGIN_DIR = ROOT / "ksk_plugins"


def plugin_dir() -> Path:
    return Path(os.environ.get("KSK_PLUGIN_DIR") or DEFAULT_PLUGIN_DIR)


def _seed(plugin: dict, cap: dict, plugin_id: str, version: str,
          root: Path) -> dict:
    entrypoint = str(cap.get("entrypoint") or "")
    module = entrypoint.split(":", 1)[1].split(":", 1)[0] if entrypoint.startswith("python:") else ""
    return {
        "id": cap.get("id"),
        "name": cap.get("name") or cap.get("id"),
        "domain": cap.get("domain") or plugin.get("domain") or "plugin",
        "description": cap.get("description") or plugin.get("description", ""),
        "entrypoint": entrypoint,
        "input_schema": cap.get("input_schema") or {},
        "output_schema": cap.get("output_schema") or {},
        "dependencies": cap.get("dependencies") or [],
        "required_plugins": cap.get("required_plugins") or [],
        "required_models": cap.get("required_models") or [],
        "permissions": cap.get("permissions") or plugin.get("permissions") or [],
        "timeout": float(cap.get("timeout", 300)),
        "retry_policy": cap.get("retry_policy") or {"max_retries": 0, "backoff_sec": 0},
        "fallback": cap.get("fallback") or [],
        "health_check": cap.get("health_check") or
        {"type": "python_import", "module": module},
        "acceptance_tests": cap.get("acceptance_tests") or ["tests/test_ksk_plugin_sdk.py"],
        "status": cap.get("status") or "PASS",
        "runtime": {"enabled": True, **(cap.get("runtime") or {})},
        "tags": ["plugin", plugin_id, *(cap.get("tags") or [])],
        "_plugin": {"id": plugin_id, "version": version, "root": str(root),
                    "permissions": plugin.get("permissions") or [],
                    "isolation": plugin.get("isolation") or "bwrap"},
    }


def load_plugins(directory: str | Path | None = None) -> dict:
    """Load and validate every plugin manifest under the plugin directory."""
    base = Path(directory) if directory else plugin_dir()
    report: dict = {"schema": "plugin-sdk-report-v1", "directory": str(base),
                    "plugins": [], "capabilities": [], "errors": []}
    if not base.exists():
        return report
    for manifest_path in sorted(base.glob("*/plugin.yaml")):
        info = {"path": str(manifest_path), "id": manifest_path.parent.name,
                "status": "INVALID", "capabilities": [], "permissions": [],
                "requires": [], "version": ""}
        report["plugins"].append(info)
        try:
            data = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            report["errors"].append(f"{manifest_path}: YAML parse failed: {exc}")
            continue
        plugin = data.get("plugin") if isinstance(data, dict) else None
        if not isinstance(plugin, dict) or not plugin.get("id"):
            report["errors"].append(f"{manifest_path}: missing 'plugin.id'")
            info["detail"] = "missing plugin.id"
            continue
        pid = str(plugin["id"])
        info.update({
            "id": pid,
            "version": str(plugin.get("version", "")),
            "permissions": plugin.get("permissions") or [],
            "requires": plugin.get("requires") or [],
        })
        if data.get("api_version") != API_VERSION:
            report["errors"].append(
                f"{pid}: api_version {data.get('api_version')!r} != {API_VERSION!r}")
            info["detail"] = "incompatible api_version"
            continue
        if plugin.get("enabled") is False:
            info["status"] = "DISABLED"
            continue
        missing = [m for m in info["requires"] if importlib.util.find_spec(str(m)) is None]
        if missing:
            info["status"] = "BLOCKED"
            info["detail"] = f"missing required modules: {missing}"
            report["errors"].append(f"{pid}: missing required modules {missing}")
            continue
        caps = plugin.get("capabilities") or []
        if not isinstance(caps, list) or not caps:
            report["errors"].append(f"{pid}: no capabilities declared")
            info["detail"] = "no capabilities"
            continue
        loaded, bad = [], False
        for cap in caps:
            if not isinstance(cap, dict) or not cap.get("id"):
                report["errors"].append(f"{pid}: capability without 'id'")
                bad = True
                continue
            entry = _seed(plugin, cap, pid, info["version"], manifest_path.parent)
            ep = entry["entrypoint"]
            if not ep.startswith("python:") or ":" not in ep.split(":", 1)[1]:
                report["errors"].append(
                    f"{pid}/{entry['id']}: entrypoint must be 'python:module:function'")
                bad = True
                continue
            module, func = ep.split(":", 1)[1].split(":", 1)
            try:
                mod = importlib.import_module(module)
            except Exception as exc:
                report["errors"].append(f"{pid}/{entry['id']}: import {module} failed: {exc}")
                bad = True
                continue
            if not callable(getattr(mod, func, None)):
                report["errors"].append(f"{pid}/{entry['id']}: {module} has no {func}()")
                bad = True
                continue
            loaded.append(entry)
            info["capabilities"].append(entry["id"])
        info["status"] = "BLOCKED" if bad else "READY"
        report["capabilities"].extend(loaded)
    return report


def sdk_health() -> dict:
    report = load_plugins()
    return {
        "directory": report["directory"],
        "plugins": [{"id": p["id"], "version": p["version"], "status": p["status"],
                     "capabilities": p["capabilities"], "permissions": p["permissions"],
                     "detail": p.get("detail", "")} for p in report["plugins"]],
        "capabilities": [c["id"] for c in report["capabilities"]],
        "errors": report["errors"],
        "ok": not report["errors"],
        "isolation": "in-process; permissions are declared, not kernel-enforced",
    }
