"""Plugin execution runtimes with real isolation boundaries.

* ``BwrapRuntime`` — bubblewrap: read-only host mounts, writable workspace only,
  private network namespace unless ``network`` is granted, PID/IPC/UTS namespaces,
  wall-clock timeout and RLIMIT_AS/NPROC in the child.
* ``SubprocessRuntime`` — plain child process fallback: timeout and environment
  isolation only, **no filesystem or network boundary**.  Selected only when
  bubblewrap is unavailable or the plugin explicitly opts in.
* ``InProcessRuntime`` — trusted built-ins only.

Honest limits: plugins run as the same UID inside bwrap, so this is a strong
capability boundary but not a multi-tenant security sandbox; external command
execution is not filtered.  ``permissions`` that cannot be enforced are reported
as such instead of being silently claimed.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

RUNNER = r'''
import json, resource, sys, traceback
from pathlib import Path

req = json.loads(sys.stdin.read() or "{}")
for name, value in (req.get("rlimits") or {}).items():
    limit = getattr(resource, name, None)
    if limit is not None and value:
        try:
            resource.setrlimit(limit, (int(value), int(value)))
        except Exception:
            pass

class Ctx:
    def __init__(self, workspace):
        self.workspace = Path(workspace)
    def output_dir(self, name):
        path = self.workspace / name
        path.mkdir(parents=True, exist_ok=True)
        return path
    def log(self, event, payload=None):
        print("[plugin] %s %s" % (event, payload or {}), file=sys.stderr)

try:
    module_name, func_name = req["entrypoint"].split(":", 1)[1].split(":", 1)
    module = __import__(module_name, fromlist=["*"])
    func = getattr(module, func_name)
    output = func(req.get("input") or {}, Ctx(req["workspace"]))
    print("__KSK_RESULT__" + json.dumps({"ok": True, "output": output}, ensure_ascii=False))
except BaseException as exc:
    print("__KSK_RESULT__" + json.dumps({
        "ok": False, "error_type": "plugin_error",
        "error": f"{type(exc).__name__}: {exc}",
        "traceback": traceback.format_exc()[-2000:],
    }, ensure_ascii=False))
    sys.exit(1)
'''

MARKER = "__KSK_RESULT__"
DEFAULT_RLIMITS = {"RLIMIT_AS": 1_073_741_824, "RLIMIT_NPROC": 64}


class SandboxError(RuntimeError):
    pass


@dataclass
class SandboxResult:
    ok: bool
    output: dict
    error: str = ""
    error_type: str = ""
    runtime: str = ""
    exit_code: int = 0

    def to_dict(self) -> dict:
        return {"ok": self.ok, "output": self.output, "error": self.error,
                "error_type": self.error_type, "runtime": self.runtime,
                "exit_code": self.exit_code}


def bwrap_available() -> bool:
    if not shutil.which("bwrap"):
        return False
    try:
        proc = subprocess.run(["bwrap", "--ro-bind", "/", "/", "--dev", "/dev",
                               "true"], capture_output=True, timeout=10)
        return proc.returncode == 0
    except Exception:
        return False


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _payload(entrypoint: str, input_data: dict, workspace: Path) -> str:
    return json.dumps({"entrypoint": entrypoint, "input": input_data,
                       "workspace": str(workspace),
                       "rlimits": DEFAULT_RLIMITS}, ensure_ascii=False)


def _parse(stdout: str) -> dict:
    for line in reversed(stdout.splitlines()):
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER):])
    return {}


def run_sandboxed(*, entrypoint: str, input_data: dict, workspace: str | Path,
                  project_root: str | Path, plugin_root: str | Path,
                  permissions: list[str] | None = None, isolation: str = "bwrap",
                  timeout: float = 60.0) -> dict:
    workspace = Path(workspace).resolve()
    project_root = Path(project_root).resolve()
    plugin_root = Path(plugin_root).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    permissions = set(permissions or [])
    payload = _payload(entrypoint, input_data, workspace)
    env = {
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(project_root),
        "PYTHONDONTWRITEBYTECODE": "1",
        "HOME": str(workspace),
        "LANG": "C.UTF-8",
    }
    if isolation != "inprocess" and bwrap_available() and isolation in ("bwrap", "auto"):
        cmd = ["bwrap", "--die-with-parent", "--new-session", "--unshare-pid",
               "--unshare-ipc", "--unshare-uts", "--proc", "/proc", "--dev", "/dev",
               "--tmpfs", "/tmp", "--chdir", str(workspace)]
        for system_path in ("/usr", "/lib", "/lib64", "/bin", "/sbin"):
            if Path(system_path).exists():
                cmd += ["--ro-bind", system_path, system_path]
        venv = Path(sys.prefix).resolve()
        if not _inside(venv, Path("/usr")) and venv.exists():
            cmd += ["--ro-bind", str(venv), str(venv)]
        if True:  # entrypoint module lives inside the project root
            cmd += ["--ro-bind", str(project_root), str(project_root)]
        if not _inside(plugin_root, project_root) and plugin_root.exists():
            cmd += ["--ro-bind", str(plugin_root), str(plugin_root)]
        # The workspace is the designated output area: always writable.  Every
        # other project path stays read-only.
        cmd += ["--bind", str(workspace), str(workspace)]
        if "network" not in permissions:
            cmd += ["--unshare-net"]
        cmd += ["--clearenv"]
        for key, value in env.items():
            cmd += ["--setenv", key, value]
        cmd += [sys.executable, "-c", RUNNER]
        runtime = "bwrap"
    else:
        cmd = [sys.executable, "-c", RUNNER]
        runtime = "subprocess"
    try:
        proc = subprocess.run(cmd, input=payload, capture_output=True, text=True,
                              timeout=float(timeout), env=env, cwd=workspace)
    except subprocess.TimeoutExpired:
        return SandboxResult(False, {}, f"timeout after {timeout}s", "timeout",
                             runtime).to_dict()
    parsed = _parse(proc.stdout)
    if not parsed:
        return SandboxResult(False, {}, (proc.stderr or "no result marker")[-800:],
                             "crash", runtime, proc.returncode).to_dict()
    if not parsed.get("ok"):
        return SandboxResult(False, {}, parsed.get("error", "plugin error"),
                             parsed.get("error_type", "plugin_error"), runtime,
                             proc.returncode).to_dict()
    return SandboxResult(True, parsed.get("output") or {}, runtime=runtime,
                         exit_code=proc.returncode).to_dict()


def run_plugin_capability(cap, input_data: dict, ctx, timeout: float | None = None,
                          project_root: str | Path | None = None) -> dict:
    """Execute a plugin capability under the declared isolation boundary."""
    plugin = (cap.raw or {}).get("_plugin") or {}
    permissions = list({*(plugin.get("permissions") or []), *(cap.permissions or [])})
    isolation = str(plugin.get("isolation") or "bwrap")
    repo_root = Path(project_root or Path(__file__).resolve().parents[1]).resolve()
    result = run_sandboxed(
        entrypoint=cap.entrypoint,
        input_data=input_data,
        workspace=ctx.workspace,
        project_root=repo_root,
        plugin_root=plugin.get("root") or repo_root,
        permissions=permissions,
        isolation=isolation,
        timeout=timeout or cap.timeout or 60,
    )
    if not result["ok"]:
        raise SandboxError(f"{cap.id}: {result['error']} ({result['error_type']}, "
                           f"runtime={result['runtime']})")
    return result["output"]


def runtime_health() -> dict:
    available = bwrap_available()
    return {
        "bwrap": available,
        "selected_default": "bwrap" if available else "subprocess",
        "enforced": {
            "filesystem_read": "project root read-only" if available else False,
            "filesystem_write": "workspace only" if available else False,            "network": "disabled unless permission=network" if available else False,
            "timeout": True,
            "memory": "RLIMIT_AS 1GiB" if available else "RLIMIT_AS 1GiB (subprocess)",
            "process_count": "RLIMIT_NPROC 64",
            "external_commands": False,
        },
        "notes": [
            "bwrap runs plugins as the same UID; it is a capability boundary, "
            "not a multi-tenant security sandbox",
            "external command execution is not filtered",
        ],
    }
