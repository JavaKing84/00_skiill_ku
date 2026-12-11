#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plugin sandbox tests with real bubblewrap boundaries.

Covers: workspace write allowed, project-root write blocked, host read blocked,
network blocked by default and allowed with permission, timeout kill, crash
isolation, and runtime health.  If bubblewrap is unavailable the suite reports
BLOCKED (exit 3) instead of pretending isolation works.
"""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.sandbox import bwrap_available, run_sandboxed, runtime_health  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


PLUGIN = r'''
import os, socket, time
from pathlib import Path

def ok(input_data, ctx):
    out = ctx.output_dir("sandbox_out")
    (out / "ok.txt").write_text("written", encoding="utf-8")
    return {"written": str(out / "ok.txt"), "cwd": os.getcwd()}

def write_project(input_data, ctx):
    target = Path(input_data["target"])
    target.write_text("evil", encoding="utf-8")
    return {"wrote": str(target)}

def read_outside(input_data, ctx):
    return {"content": Path(input_data["target"]).read_text(encoding="utf-8")[:20]}

def network(input_data, ctx):
    with socket.create_connection((input_data["host"], int(input_data["port"])), 2):
        return {"connected": True}

def crash(input_data, ctx):
    raise RuntimeError("plugin exploded")

def sleepy(input_data, ctx):
    time.sleep(float(input_data.get("seconds", 5)))
    return {"slept": True}
'''


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def call(proj: Path, workspace: Path, func: str, payload: dict, *,
         permissions: list[str] | None = None, timeout: float = 30) -> dict:
    return run_sandboxed(
        entrypoint=f"python:sandbox_plugin:{func}", input_data=payload,
        workspace=workspace, project_root=proj,
        plugin_root=proj,
        permissions=permissions or [], isolation="bwrap", timeout=timeout)


def main() -> int:
    if not bwrap_available():
        print("BLOCKED test_ksk_sandbox: bubblewrap unavailable on this host")
        return 3
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "proj"
        proj.mkdir(parents=True)
        module_path = proj / "sandbox_plugin.py"
        module_path.write_text(PLUGIN, encoding="utf-8")
        workspace = Path(td) / "ws"

        # 1) allowed workspace write
        result = call(proj, workspace, "ok", {}, permissions=["read", "write"])
        check(result["ok"] and result["runtime"] == "bwrap",
              f"plugin runs inside bwrap ({result.get('runtime')}, {result.get('error')})")
        check((workspace / "sandbox_out" / "ok.txt").exists(),
              "workspace write really happened")

        # 2) project root is read-only
        target = proj / "evil.txt"
        result = call(proj, workspace, "write_project", {"target": str(target)},
                      permissions=["read", "write"])
        check(not result["ok"] and result["error_type"] == "plugin_error",
              f"writing the project root is blocked: {result['error'][:120]}")
        check(not target.exists(), "blocked write left no file behind")

        # 3) host files outside the sandbox are invisible
        result = call(proj, workspace, "read_outside", {"target": "/etc/shadow"},
                      permissions=["read"])
        check(not result["ok"], f"reading /etc/shadow is blocked: {result['error'][:120]}")

        # 4) network: denied by default, allowed with permission
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        denied = call(proj, workspace, "network", {"host": "127.0.0.1", "port": port},
                      permissions=["read"])
        check(not denied["ok"], f"network denied without permission: {denied['error'][:100]}")
        allowed = call(proj, workspace, "network", {"host": "127.0.0.1", "port": port},
                       permissions=["read", "network"])
        check(allowed["ok"] and allowed["output"].get("connected"),
              f"network works when explicitly granted: {allowed.get('error','')[:100]}")
        server.shutdown()

        # 5) timeout kills the child
        started = time.time()
        result = call(proj, workspace, "sleepy", {"seconds": 5}, timeout=1)
        check(not result["ok"] and result["error_type"] == "timeout",
              f"slow plugin is terminated ({result['error_type']})")
        check(time.time() - started < 4, "timeout returns promptly")

        # 6) crash is isolated from the host
        result = call(proj, workspace, "crash", {})
        check(not result["ok"] and result["error_type"] == "plugin_error",
              "plugin crash is reported as an error, host survives")
        check("plugin exploded" in (result["error"] or ""), "crash reason is preserved")

        # 7) health surface
        health = runtime_health()
        check(health["bwrap"] is True and health["selected_default"] == "bwrap",
              "runtime health reports bwrap as default")
        check(health["enforced"]["external_commands"] is False,
              "unsupported enforcement is stated as False")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_sandbox: {checks} checks (fs/network/timeout/crash/health)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
