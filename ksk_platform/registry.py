"""Capability registry loader and validator.

The registry is executed, not just read: every runtime capability must have a
real entrypoint, its health check is evaluated, and the scheduler refuses to
plan tasks for unknown or unhealthy capabilities.
"""
from __future__ import annotations

import importlib
import importlib.util
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .config import REGISTRY_PATH, ROOT, tool_env

ALLOWED_STATUS = {
    "DISCOVERED", "CONFIGURED", "CONNECTED", "PASS", "PARTIAL",
    "BLOCKED", "FAIL", "NOT_TESTED", "DEPRECATED",
}
REQUIRED_RUNTIME_FIELDS = (
    "id", "name", "domain", "description", "entrypoint", "input_schema",
    "output_schema", "dependencies", "required_plugins", "required_models",
    "permissions", "timeout", "retry_policy", "fallback", "health_check",
    "acceptance_tests", "status",
)


@dataclass
class Capability:
    id: str
    name: str
    domain: str
    description: str
    entrypoint: str | None
    input_schema: dict = field(default_factory=dict)
    output_schema: dict = field(default_factory=dict)
    dependencies: list = field(default_factory=list)
    required_plugins: list = field(default_factory=list)
    required_models: list = field(default_factory=list)
    permissions: list = field(default_factory=list)
    timeout: float = 600.0
    retry_policy: dict = field(default_factory=dict)
    fallback: list = field(default_factory=list)
    health_check: dict = field(default_factory=dict)
    acceptance_tests: list = field(default_factory=list)
    status: str = "DISCOVERED"
    runtime_enabled: bool = False
    tags: list = field(default_factory=list)
    plugin_id: str = ""
    plugin_version: str = ""
    raw: dict = field(default_factory=dict)

    @property
    def executable(self) -> bool:
        return bool(self.runtime_enabled and self.entrypoint)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "domain": self.domain,
            "description": self.description, "entrypoint": self.entrypoint,
            "status": self.status, "runtime_enabled": self.runtime_enabled,
            "timeout": self.timeout, "fallback": self.fallback,
            "permissions": self.permissions, "required_plugins": self.required_plugins,
            "required_models": self.required_models, "tags": self.tags,
            "plugin_id": self.plugin_id, "plugin_version": self.plugin_version,
        }


class CapabilityRegistry:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or REGISTRY_PATH)
        self._caps: dict[str, Capability] = {}
        self._errors: list[str] = []
        self._warnings: list[str] = []
        self._mtime: float | None = None
        self._plugin_report: dict = {"plugins": [], "capabilities": [], "errors": []}
        self.load()

    def load(self) -> "CapabilityRegistry":
        self._caps.clear()
        self._errors, self._warnings = [], []
        if not self.path.exists():
            self._errors.append(f"registry not found: {self.path}")
            return self
        try:
            data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            self._errors.append(f"YAML parse failed: {exc}")
            return self
        entries = data.get("capabilities") or []
        if not isinstance(entries, list):
            self._errors.append("capabilities must be a list")
            return self
        for raw in entries:
            if not isinstance(raw, dict) or not raw.get("id"):
                self._errors.append(f"invalid capability entry: {raw!r}")
                continue
            cap = self._parse(raw)
            if cap.id in self._caps:
                self._errors.append(f"duplicate capability id: {cap.id}")
                continue
            self._caps[cap.id] = cap
        # Plugin capabilities are merged after the core registry.  A plugin can
        # add a capability but can never shadow a core one.
        try:
            from .plugins import load_plugins
            self._plugin_report = load_plugins()
        except Exception as exc:
            self._plugin_report = {"plugins": [], "capabilities": [], "errors": []}
            self._errors.append(f"plugin sdk unavailable: {exc}")
        for raw in self._plugin_report.get("capabilities") or []:
            cap = self._parse(raw)
            if cap.id in self._caps:
                self._errors.append(f"duplicate capability id from plugin: {cap.id}")
                continue
            self._caps[cap.id] = cap
        for err in self._plugin_report.get("errors") or []:
            # A broken third-party plugin is reported and skipped; it must not
            # invalidate the core capability set.
            self._warnings.append(f"plugin: {err}")
        self._mtime = self.path.stat().st_mtime
        return self

    def _parse(self, raw: dict) -> Capability:
        runtime = raw.get("runtime") or {}
        entrypoint = raw.get("entrypoint")
        enabled = bool(entrypoint) and bool(runtime.get("enabled", True))
        plugin_info = raw.get("_plugin") or {}
        return Capability(
            id=raw["id"],
            name=raw.get("name", raw["id"]),
            domain=raw.get("domain") or (raw.get("preferred_impl") or "").split("/")[0] or "legacy",
            description=raw.get("description", ""),
            entrypoint=entrypoint,
            input_schema=raw.get("input_schema") or {},
            output_schema=raw.get("output_schema") or {},
            dependencies=raw.get("dependencies") or raw.get("depends_on") or [],
            required_plugins=raw.get("required_plugins") or [],
            required_models=raw.get("required_models") or [],
            permissions=raw.get("permissions") or [],
            timeout=float(raw.get("timeout", runtime.get("timeout", 600))),
            retry_policy=raw.get("retry_policy") or {},
            fallback=raw.get("fallback") or [],
            health_check=raw.get("health_check") or {},
            acceptance_tests=raw.get("acceptance_tests") or [],
            status=raw.get("status", "DISCOVERED"),
            runtime_enabled=enabled,
            tags=raw.get("tags") or [],
            plugin_id=str(plugin_info.get("id", "")),
            plugin_version=str(plugin_info.get("version", "")),
            raw=raw,
        )

    def plugin_report(self) -> dict:
        return self._plugin_report

    # ------------------------------------------------------------------ query
    def all(self) -> list[Capability]:
        return list(self._caps.values())

    def get(self, cap_id: str) -> Capability | None:
        return self._caps.get(cap_id)

    def executables(self, domain: str | None = None) -> list[Capability]:
        return [c for c in self._caps.values()
                if c.executable and (domain is None or c.domain == domain)]

    def find(self, query: str) -> list[Capability]:
        q = query.lower()
        hits = []
        for c in self._caps.values():
            hay = " ".join([c.id, c.name, c.domain, c.description, " ".join(c.tags)]).lower()
            if q in hay:
                hits.append(c)
        return hits

    # ------------------------------------------------------------- validation
    def validate(self) -> dict:
        errors, warnings = list(self._errors), list(self._warnings)
        for cap in self._caps.values():
            if cap.status not in ALLOWED_STATUS:
                errors.append(f"{cap.id}: illegal status {cap.status}")
            missing = [f for f in REQUIRED_RUNTIME_FIELDS if f not in cap.raw]
            if missing:
                if cap.executable:
                    errors.append(f"{cap.id}: runtime capability missing fields {missing}")
                else:
                    warnings.append(f"{cap.id}: legacy entry missing runtime fields {missing}")
            if cap.executable:
                ok, detail = self.check_entrypoint(cap)
                if not ok:
                    errors.append(f"{cap.id}: entrypoint invalid: {detail}")
                if cap.status == "PASS":
                    okh, detailh = self.health_check(cap)
                    if not okh:
                        errors.append(f"{cap.id}: marked PASS but health check failed: {detailh}")
        return {
            "ok": not errors,
            "capabilities": len(self._caps),
            "runtime_capabilities": len(self.executables()),
            "plugins": {
                "count": len(self._plugin_report.get("plugins") or []),
                "ok": not (self._plugin_report.get("errors") or []),
                "errors": self._plugin_report.get("errors") or [],
                "loaded": [p["id"] for p in self._plugin_report.get("plugins") or []
                           if p.get("status") == "READY"],
            },
            "errors": errors,
            "warnings": warnings,
        }

    def check_entrypoint(self, cap: Capability) -> tuple[bool, str]:
        ep = cap.entrypoint or ""
        if ep.startswith("python:"):
            target = ep.split(":", 1)[1]
            if ":" not in target:
                return False, "python entrypoint must be module:function"
            module, func = target.split(":", 1)
            try:
                mod = importlib.import_module(module)
            except Exception as exc:
                return False, f"cannot import {module}: {exc}"
            return (hasattr(mod, func), "ok" if hasattr(mod, func) else f"{module} has no {func}")
        if ep.startswith("subprocess:"):
            rel = ep.split(":", 1)[1]
            p = Path(rel)
            if not p.is_absolute():
                p = ROOT / rel
            return (p.exists(), str(p) if p.exists() else f"missing {p}")
        if ep.startswith("builtin:"):
            return True, "builtin"
        return False, f"unknown entrypoint scheme: {ep}"

    def health_check(self, cap: Capability) -> tuple[bool, str]:
        hc = cap.health_check or {}
        kind = hc.get("type", "none")
        if kind in ("none", ""):
            return (cap.executable, "no health check declared")
        if kind == "python_import":
            module = hc.get("module") or hc.get("target", "")
            try:
                importlib.import_module(module)
                return True, f"import {module} ok"
            except Exception as exc:
                return False, f"import {module} failed: {exc}"
        if kind == "file":
            p = Path(hc.get("path", ""))
            if not p.is_absolute():
                p = ROOT / p
            return (p.exists(), str(p))
        if kind == "command":
            cmd = hc.get("command", "")
            found = shutil.which(cmd)
            return (bool(found), found or f"{cmd} not found")
        if kind == "subprocess":
            cmd = hc.get("command") or []
            if isinstance(cmd, str):
                cmd = [cmd]
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=15,
                                   env=tool_env())
                return (p.returncode == 0, (p.stdout or p.stderr)[:300])
            except Exception as exc:
                return False, str(exc)
        if kind == "python_callable":
            target = hc.get("target", "")
            try:
                module, func = target.split(":")
                ok = callable(getattr(importlib.import_module(module), func))
                return (ok, target)
            except Exception as exc:
                return False, str(exc)
        return False, f"unknown health_check type: {kind}"

    def health_report(self) -> list[dict]:
        report = []
        for cap in self.all():
            entry_ok, entry_detail = self.check_entrypoint(cap) if cap.entrypoint else (False, "no entrypoint")
            health_ok, health_detail = self.health_check(cap) if cap.executable else (False, "not runtime-enabled")
            entry = {
                **cap.to_dict(),
                "entrypoint_ok": entry_ok,
                "entrypoint_detail": entry_detail,
                "health_ok": health_ok,
                "health_detail": health_detail,
            }
            # 未 PASS 的条目必须自带"为什么 + 怎么解锁"，否则调用方只能看到
            # 一个状态词，分不清是坏了、没重跑，还是在等外部凭据。
            if cap.status != "PASS":
                unblock = (cap.raw or {}).get("unblock")
                if unblock:
                    entry["unblock"] = unblock
            report.append(entry)
        return report

    def dependency_check(self, cap_id: str) -> dict:
        cap = self.get(cap_id)
        if not cap:
            return {"ok": False, "missing": [cap_id]}
        missing = []
        for dep in cap.dependencies:
            if isinstance(dep, dict):
                dep_id = dep.get("id") or dep.get("capability")
            else:
                dep_id = dep
            if dep_id and dep_id not in self._caps:
                missing.append(dep_id)
        for plugin in cap.required_plugins:
            plugin_id = plugin.get("id") if isinstance(plugin, dict) else plugin
            if not plugin_id:
                continue
            try:
                from .plugin_manager import PluginManager
                pm = PluginManager()
                if not pm.check(str(plugin_id)).get("ok"):
                    missing.append(f"plugin:{plugin_id}")
            except Exception as exc:
                missing.append(f"plugin:{plugin_id}({exc})")
        return {"ok": not missing, "missing": missing}
