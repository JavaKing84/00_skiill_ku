#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Agent console tests: auth, root restriction, create/poll/cancel/approve on
real runs, events endpoint and no credential leakage in HTML.
"""
from __future__ import annotations

import http.client
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.agent import AgentStore  # noqa: E402
from ksk_platform.state import TaskStore  # noqa: E402
from ksk_platform.webui import make_server  # noqa: E402

failures: list[str] = []
checks = 0
TOKEN = "test-token"


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def request(port: int, method: str, path: str, body: dict | None = None,
            token: str | None = TOKEN) -> tuple[int, dict | str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-KSK-Token"] = token
    payload = json.dumps(body).encode() if body is not None else None
    conn.request(method, path, body=payload, headers=headers)
    resp = conn.getresponse()
    raw = resp.read().decode()
    conn.close()
    if resp.getheader("Content-Type", "").startswith("application/json"):
        return resp.status, json.loads(raw)
    return resp.status, raw


def make_project(base: Path, slow: bool = False) -> Path:
    proj = base / f"proj_{time.time_ns()}"
    (proj / "tests").mkdir(parents=True)
    (proj / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    sleep = "\nimport time\ntime.sleep(0.2)\n" if slow else "\n"
    (proj / "tests" / "test_calc.py").write_text(
        f"import unittest\nimport calc{sleep}\n"
        "class T(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(calc.add(2, 3), 5)\n", encoding="utf-8")
    (proj / "obsolete.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    return proj


def wait_state(port: int, run_id: str, states: set[str], timeout: float = 20) -> dict:
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        code, data = request(port, "GET", f"/api/agents/{run_id}")
        if code == 200:
            last = data
            if data["run"]["state"] in states:
                return data
        time.sleep(0.2)
    return last


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        store = TaskStore(base / "wf.db")
        plan = {"workflow_type": "demo", "inputs": {}, "tasks": [{
            "task_id": "alpha", "capability_id": "demo.word_count", "name": "a",
            "depends_on": [], "input": {}, "timeout": 10, "max_retries": 0,
            "fallback": [], "optional": False, "approval_required": False}]}
        wid = store.create_workflow("console workflow", plan, {"inputs": {}})
        store.mark_status(f"{wid}__alpha", "SUCCEEDED", output={}, finished=True)

        server = make_server(store, "127.0.0.1", 0, token=TOKEN,
                             agent_store=AgentStore(base / "agent.db"),
                             allowed_roots=[base], allow_scripted=True)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()

        # read endpoints + auth
        code, data = request(port, "GET", "/api/workflows", token=None)
        check(code == 200 and data["count"] == 1, "workflow snapshot is readable")
        code, data = request(port, "GET", f"/api/workflows/{wid}/events", token=None)
        check(code == 200 and "events" in data, "workflow events endpoint works")
        code, _ = request(port, "POST", "/api/agents", {"task": "x"}, token=None)
        check(code == 401, "management without token is rejected")
        code, data = request(port, "POST", "/api/agents",
                             {"task": "x", "project_root": "/etc"})
        check(code == 403 and "outside allowed roots" in data["error"],
              "project root outside allowlist is rejected")

        # create + run + poll
        proj = make_project(base)
        actions = [
            {"tool": "run_tests", "args": {"target": "tests"}},
            {"tool": "edit", "args": {"path": "calc.py", "old": "return a - b",
                                      "new": "return a + b"}},
            {"tool": "run_tests", "args": {"target": "tests"}},
            {"tool": "finish", "args": {}, "status": "SUCCEEDED"},
        ]
        code, created = request(port, "POST", "/api/agents", {
            "task": "fix calc", "project_root": str(proj), "scripted_actions": actions})
        check(code == 200 and created.get("run_id"), f"run created ({created})")
        snap = wait_state(port, created["run_id"], {"SUCCEEDED", "FAILED", "CANCELLED"})
        check(snap and snap["run"]["state"] == "SUCCEEDED", "run finishes SUCCEEDED")
        check("return a + b" in (proj / "calc.py").read_text(), "web-created run fixed the file")

        # cancel a slow run
        slow = make_project(base, slow=True)
        loop = [{"tool": "run_tests", "args": {"target": "tests"}}] * 40
        code, created2 = request(port, "POST", "/api/agents", {
            "task": "slow loop", "project_root": str(slow), "scripted_actions": loop,
            "time_budget_sec": 120})
        time.sleep(0.5)
        code, _ = request(port, "POST", f"/api/agents/{created2['run_id']}/cancel", {})
        snap2 = wait_state(port, created2["run_id"], {"CANCELLED"})
        check(code == 200 and snap2 and snap2["run"]["state"] == "CANCELLED",
              "cancel endpoint really stops the run")

        # approval flow
        proj3 = make_project(base)
        code, created3 = request(port, "POST", "/api/agents", {
            "task": "cleanup", "project_root": str(proj3), "scripted_actions": [
                {"tool": "delete_path", "args": {"path": "obsolete.txt", "reason": "cleanup"}},
                {"tool": "finish", "args": {}, "status": "SUCCEEDED"}]})
        snap3 = wait_state(port, created3["run_id"], {"WAITING_APPROVAL"})
        check(snap3 and snap3["run"]["state"] == "WAITING_APPROVAL",
              "dangerous action pauses for approval")
        code, _ = request(port, "POST", f"/api/agents/{created3['run_id']}/approve", {})
        check(code == 400, "approval without confirm is rejected")
        code, _ = request(port, "POST", f"/api/agents/{created3['run_id']}/approve",
                          {"confirm": True})
        snap3 = wait_state(port, created3["run_id"], {"SUCCEEDED", "FAILED"})
        check(code == 200 and snap3["run"]["state"] == "SUCCEEDED",
              "confirmed approval executes and finishes")
        check(not (proj3 / "obsolete.txt").exists(), "approved deletion happened")

        # listing + no token leakage
        code, agents = request(port, "GET", "/api/agents", token=None)
        check(code == 200 and agents["count"] >= 3, "agent list endpoint works")
        check("bwrap" in agents["runtime"], "runtime health is exposed")
        code, page = request(port, "GET", "/", token=None)
        check(code == 200 and TOKEN not in page, "HTML never contains the console token")
        check("Agent 控制台" in page, "HTML console renders")

        server.shutdown()

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_console: {checks} checks (auth/roots/create/cancel/approve/leak)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
