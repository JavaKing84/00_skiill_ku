"""Plugin manager: catalog, health, permissions, install/rollback and research.

Third-party installation is never silent: ``install`` defaults to dry-run and
requires both ``approve`` and, for plugins declaring permissions,
``allow_permissions``.  Remote/API plugins only produce configuration
candidates; no secret is written anywhere.
"""
from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import yaml

from .config import CACHE_DIR, PLUGIN_CATALOG_PATH, ROOT, RUNTIME_DIR, resolve_ffmpeg, resolve_ffprobe

LOCK_PATH = RUNTIME_DIR / "plugin-lock.json"
META_PATH = CACHE_DIR / "plugin_metadata.json"
VENDOR_DIR = RUNTIME_DIR / "vendor"


class PluginManager:
    def __init__(self, catalog_path: str | Path | None = None):
        self.catalog_path = Path(catalog_path or PLUGIN_CATALOG_PATH)
        self.catalog = yaml.safe_load(self.catalog_path.read_text(encoding="utf-8")) or {}
        self.metadata = self._load_metadata()

    def _load_metadata(self) -> dict:
        if META_PATH.exists():
            try:
                return json.loads(META_PATH.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save_metadata(self) -> None:
        META_PATH.parent.mkdir(parents=True, exist_ok=True)
        META_PATH.write_text(json.dumps(self.metadata, ensure_ascii=False, indent=2),
                             encoding="utf-8")

    def _plugins(self) -> dict[str, dict]:
        return {p["id"]: p for p in (self.catalog.get("plugins") or []) if p.get("id")}

    # ------------------------------------------------------------------ query
    def list(self) -> list[dict]:
        out = []
        for pid, p in self._plugins().items():
            c = self.check(pid)
            out.append({**p, "check": c})
        return out

    def info(self, plugin_id: str) -> dict:
        p = self._plugins().get(plugin_id)
        if not p:
            raise KeyError(f"plugin not found: {plugin_id}")
        return {**p, "check": self.check(plugin_id),
                "github_metadata": self.metadata.get(plugin_id)}

    def search(self, query: str) -> list[dict]:
        q = query.lower()
        return [{**p, "check": self.check(pid)}
                for pid, p in self._plugins().items()
                if q in json.dumps(p, ensure_ascii=False).lower()]

    # ------------------------------------------------------------------ check
    def check(self, plugin_id: str) -> dict:
        p = self._plugins().get(plugin_id)
        if not p:
            return {"ok": False, "status": "NOT_FOUND", "detail": plugin_id}
        ptype = p.get("type")
        if ptype == "pip":
            module = p.get("module", "")
            found = bool(importlib.util.find_spec(module)) if module else False
            version = None
            dist = (p.get("spec") or "").split(">=")[0].split("==")[0].strip() or module
            try:
                version = importlib.metadata.version(dist)
            except Exception:
                pass
            return {"ok": found, "status": "INSTALLED" if found else "MISSING",
                    "detail": f"module {module} {'found' if found else 'missing'}",
                    "version": version}
        if ptype == "system":
            missing = []
            for cmd in p.get("command", []):
                path = None
                if cmd == "ffmpeg":
                    try:
                        path = resolve_ffmpeg()
                    except Exception:
                        path = None
                elif cmd == "ffprobe":
                    try:
                        path = resolve_ffprobe()
                    except Exception:
                        path = None
                else:
                    path = shutil.which(cmd)
                if not path:
                    missing.append(cmd)
            return {"ok": not missing, "status": "READY" if not missing else "MISSING",
                    "detail": "all commands found" if not missing else f"missing {missing}"}
        if ptype in ("remote_api", "remote_mcp"):
            envs = p.get("env") or []
            present = [e for e in envs if os.environ.get(e)]
            ok = bool(present) if envs else True
            return {"ok": ok, "status": "CONFIGURED" if ok else "UNCONFIGURED",
                    "detail": f"env present={['***' if e in present else e for e in envs]}"}
        if ptype == "git":
            d = VENDOR_DIR / plugin_id
            return {"ok": d.exists(), "status": "INSTALLED" if d.exists() else "MISSING",
                    "detail": str(d)}
        return {"ok": False, "status": "UNKNOWN", "detail": f"unknown type {ptype}"}

    def health(self) -> dict:
        checks = [{"id": pid, **self.check(pid)} for pid in self._plugins()]
        required = [c for c in checks if
                    (self._plugins()[c["id"]].get("install_policy") in ("auto", "recommended", "system"))]
        return {"ok": all(c["ok"] for c in required), "checks": checks}

    # ---------------------------------------------------------------- install
    def install(self, plugin_id: str, *, dry_run: bool = True, approve: bool = False,
                allow_permissions: bool = False) -> dict:
        p = self._plugins().get(plugin_id)
        if not p:
            return {"ok": False, "status": "NOT_FOUND", "plugin": plugin_id}
        perms = p.get("permissions") or []
        if perms and not allow_permissions:
            return {"ok": False, "status": "PERMISSION_REQUIRED",
                    "detail": f"declares permissions {perms}; re-run with allow_permissions",
                    "plugin": plugin_id}
        ptype = p.get("type")
        current = self.check(plugin_id)
        if current["ok"]:
            return {"ok": True, "status": "ALREADY_INSTALLED", "plugin": plugin_id,
                    "detail": current}
        if ptype == "pip":
            cmd = [sys.executable, "-m", "pip", "install", p["spec"]]
            if dry_run:
                return {"ok": True, "status": "DRY_RUN", "plugin": plugin_id, "command": cmd,
                        "note": "no third-party code installed without approve=True"}
            if not approve:
                return {"ok": False, "status": "APPROVAL_REQUIRED", "command": cmd,
                        "plugin": plugin_id}
            before = self._pip_freeze()
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            after_ok = self.check(plugin_id)["ok"]
            if proc.returncode != 0 or not after_ok:
                self._rollback_pip(plugin_id, before)
                return {"ok": False, "status": "FAILED_ROLLED_BACK",
                        "stderr": (proc.stderr or "")[-1200:], "plugin": plugin_id}
            self._lock_write(plugin_id, p.get("spec") or "")
            return {"ok": True, "status": "INSTALLED", "stdout": (proc.stdout or "")[-500:],
                    "plugin": plugin_id}
        if ptype == "system":
            missing = current.get("detail")
            return {"ok": False, "status": "SYSTEM_INSTALL_REQUIRED",
                    "detail": f"{missing}. Install via the OS package manager; this runtime "
                              "does not run sudo or change system packages automatically.",
                    "plugin": plugin_id}
        if ptype in ("remote_api", "remote_mcp"):
            envs = p.get("env") or []
            candidate = {"mcpServers": {plugin_id: {
                "url": p.get("url", ""),
                "headers": {e: f"${{{e}}}" for e in envs},
            }}} if ptype == "remote_mcp" else {"env": {e: f"${{{e}}}" for e in envs}}
            return {"ok": True, "status": "CONFIG_CANDIDATE", "candidate": candidate,
                    "detail": "configure credentials manually; no secret written",
                    "plugin": plugin_id}
        if ptype == "git":
            if dry_run or not approve:
                return {"ok": True, "status": "DRY_RUN", "plugin": plugin_id,
                        "command": ["git", "clone", p.get("source", ""), str(VENDOR_DIR / plugin_id)]}
            VENDOR_DIR.mkdir(parents=True, exist_ok=True)
            dest = VENDOR_DIR / plugin_id
            backup = VENDOR_DIR / f"{plugin_id}.bak"
            if dest.exists():
                if backup.exists():
                    shutil.rmtree(backup, ignore_errors=True)
                shutil.move(str(dest), str(backup))
            proc = subprocess.run(["git", "clone", p["source"], str(dest)],
                                  capture_output=True, text=True, timeout=600)
            if proc.returncode != 0:
                shutil.rmtree(dest, ignore_errors=True)
                if backup.exists():
                    shutil.move(str(backup), str(dest))
                return {"ok": False, "status": "FAILED_ROLLED_BACK",
                        "stderr": (proc.stderr or "")[-800:], "plugin": plugin_id}
            self._lock_write(plugin_id, p.get("version", "HEAD"))
            return {"ok": True, "status": "INSTALLED", "path": str(dest), "plugin": plugin_id}
        return {"ok": False, "status": "UNSUPPORTED_TYPE", "plugin": plugin_id}

    def update(self, plugin_id: str, *, dry_run: bool = True, approve: bool = False,
               allow_permissions: bool = False) -> dict:
        p = self._plugins().get(plugin_id)
        if not p:
            return {"ok": False, "status": "NOT_FOUND", "plugin": plugin_id}
        perms = p.get("permissions") or []
        if perms and not allow_permissions:
            return {"ok": False, "status": "PERMISSION_REQUIRED",
                    "detail": f"declares permissions {perms}", "plugin": plugin_id}
        ptype = p.get("type")
        if ptype == "pip":
            cmd = [sys.executable, "-m", "pip", "install", "--upgrade", p.get("spec", plugin_id)]
            if dry_run or not approve:
                return {"ok": dry_run, "status": "DRY_RUN" if dry_run else "APPROVAL_REQUIRED",
                        "command": cmd, "plugin": plugin_id}
            before = self._pip_freeze()
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if proc.returncode != 0:
                self._rollback_pip(plugin_id, before)
                return {"ok": False, "status": "FAILED_ROLLED_BACK",
                        "stderr": (proc.stderr or "")[-1000:], "plugin": plugin_id}
            self._lock_write(plugin_id, p.get("spec") or self.check(plugin_id).get("version", ""))
            return {"ok": True, "status": "UPDATED", "plugin": plugin_id}
        if ptype == "git":
            dest = VENDOR_DIR / plugin_id
            if not dest.exists():
                return self.install(plugin_id, dry_run=dry_run, approve=approve,
                                    allow_permissions=allow_permissions)
            cmd = ["git", "-C", str(dest), "pull", "--ff-only"]
            if dry_run or not approve:
                return {"ok": dry_run, "status": "DRY_RUN" if dry_run else "APPROVAL_REQUIRED",
                        "command": cmd, "plugin": plugin_id}
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            return {"ok": proc.returncode == 0,
                    "status": "UPDATED" if proc.returncode == 0 else "FAILED_KEPT_OLD",
                    "stderr": (proc.stderr or "")[-500:], "plugin": plugin_id}
        if ptype in ("remote_api", "remote_mcp"):
            return {"ok": True, "status": "EXTERNAL_MANAGED",
                    "detail": "update is controlled by the provider; no local code to update",
                    "plugin": plugin_id}
        return {"ok": False, "status": "UNSUPPORTED_TYPE", "plugin": plugin_id}

    def uninstall(self, plugin_id: str, *, approve: bool = False) -> dict:
        p = self._plugins().get(plugin_id)
        if not p:
            return {"ok": False, "status": "NOT_FOUND"}
        if p.get("type") == "system":
            return {"ok": False, "status": "REFUSED",
                    "detail": "system tools are managed by the OS, not this manager"}
        if not approve:
            return {"ok": False, "status": "APPROVAL_REQUIRED"}
        if p.get("type") == "pip":
            dist = (p.get("spec") or "").split(">=")[0].split("==")[0].strip()
            proc = subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", dist],
                                  capture_output=True, text=True, timeout=300)
            return {"ok": proc.returncode == 0, "status": "UNINSTALLED" if proc.returncode == 0 else "FAILED",
                    "stdout": (proc.stdout or "")[-500:]}
        if p.get("type") == "git":
            dest = VENDOR_DIR / plugin_id
            shutil.rmtree(dest, ignore_errors=True)
            return {"ok": not dest.exists(), "status": "UNINSTALLED"}
        return {"ok": False, "status": "REFUSED", "detail": f"cannot uninstall type {p.get('type')}"}

    def lock(self, plugin_id: str | None = None) -> dict:
        if plugin_id:
            p = self._plugins().get(plugin_id)
            if not p:
                raise KeyError(plugin_id)
            self._lock_write(plugin_id, p.get("version") or p.get("spec") or "unknown")
            return self._lock_read()
        for pid, p in self._plugins().items():
            if self.check(pid)["ok"]:
                self._lock_write(pid, p.get("version") or p.get("spec") or "installed")
        return self._lock_read()

    def _lock_read(self) -> dict:
        if LOCK_PATH.exists():
            return json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        return {}

    def _lock_write(self, plugin_id: str, version: str) -> None:
        data = self._lock_read()
        data[plugin_id] = {"version": version, "locked_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        LOCK_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def _pip_freeze() -> str:
        p = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True)
        return p.stdout or ""

    def _rollback_pip(self, plugin_id: str, before: str) -> None:
        """Best-effort rollback: uninstall the failed distribution if it appeared."""
        p = self._plugins().get(plugin_id) or {}
        dist = (p.get("spec") or "").split(">=")[0].split("==")[0].strip()
        if dist and dist not in before:
            subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", dist],
                           capture_output=True, text=True, timeout=300)

    def conflicts(self) -> list[dict]:
        seen: dict[str, str] = {}
        out = []
        for pid, p in self._plugins().items():
            for cap in p.get("provides") or []:
                if cap in seen and seen[cap] != pid:
                    out.append({"provide": cap, "plugins": [seen[cap], pid]})
                else:
                    seen[cap] = pid
        return out

    # -------------------------------------------------------------- research
    def refresh_metadata(self, plugin_ids: list[str] | None = None) -> dict:
        """Fetch real GitHub stars/forks/license/last-push for catalog entries."""
        results = {}
        for pid, p in self._plugins().items():
            if plugin_ids and pid not in plugin_ids:
                continue
            repo = p.get("github")
            if not repo:
                continue
            url = f"https://api.github.com/repos/{repo}"
            req = urllib.request.Request(url, headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "00-skill-ku-plugin-manager",
            })
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                results[pid] = {
                    "repo": repo,
                    "stars": data.get("stargazers_count"),
                    "forks": data.get("forks_count"),
                    "open_issues": data.get("open_issues_count"),
                    "license": (data.get("license") or {}).get("spdx_id"),
                    "archived": data.get("archived"),
                    "pushed_at": data.get("pushed_at"),
                    "default_branch": data.get("default_branch"),
                    "html_url": data.get("html_url"),
                    "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }
            except Exception as exc:
                results[pid] = {"repo": repo, "error": str(exc)[:300],
                                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            time.sleep(0.4)
        self.metadata.update(results)
        self._save_metadata()
        return results
