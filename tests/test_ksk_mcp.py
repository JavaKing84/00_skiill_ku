#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Real MCP stdio protocol test: initialize, tools/list, tools/call, error handling."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


class Client:
    def __init__(self, proc):
        self.proc = proc
        self.next_id = 1

    def send(self, payload: dict) -> None:
        self.proc.stdin.write((json.dumps(payload) + "\n").encode())
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> dict:
        msg_id = self.next_id
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": msg_id, "method": method,
                   "params": params or {}})
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(f"server closed stdout while waiting for {method}")
        data = json.loads(line.decode())
        if data.get("id") != msg_id:
            raise RuntimeError(f"unexpected id for {method}: {data}")
        return data

    def notify(self, method: str, params: dict | None = None) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params or {}})


def main() -> int:
    failures = []
    with tempfile.TemporaryDirectory() as td:
        env = dict(os.environ)
        env["KSK_RUNTIME_DIR"] = td
        env["KSK_DB"] = str(Path(td) / "mcp.db")
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.Popen([PY, "-m", "ksk_platform.mcp_server"], cwd=str(ROOT),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env)
        try:
            c = Client(proc)
            init = c.request("initialize", {"protocolVersion": "2024-11-05",
                                            "clientInfo": {"name": "pytest", "version": "1"}})
            if "result" not in init or init["result"]["serverInfo"]["name"] != "00-skill-ku-platform":
                failures.append(f"initialize failed: {init}")
            c.notify("notifications/initialized")

            tools = c.request("tools/list")
            names = {t["name"] for t in tools["result"]["tools"]}
            for required in ("ksk_doctor", "ksk_capabilities", "ksk_plan", "ksk_run",
                             "ksk_video_produce", "ksk_status", "ksk_resume"):
                if required not in names:
                    failures.append(f"tool missing: {required}")
            if len(names) < 12:
                failures.append(f"too few MCP tools: {len(names)}")

            doctor = c.request("tools/call", {"name": "ksk_doctor", "arguments": {}})
            if doctor["result"].get("isError"):
                failures.append(f"doctor tool error: {doctor}")
            else:
                payload = json.loads(doctor["result"]["content"][0]["text"])
                if not payload.get("registry_validation", {}).get("ok"):
                    failures.append(f"doctor registry not ok: {payload.get('registry_validation')}")

            caps = c.request("tools/call", {"name": "ksk_capabilities", "arguments": {}})
            caps_payload = json.loads(caps["result"]["content"][0]["text"])
            if caps_payload.get("count", 0) < 40:
                failures.append(f"capabilities via MCP too few: {caps_payload.get('count')}")

            plan = c.request("tools/call", {"name": "ksk_plan", "arguments": {
                "goal": "制作 20 秒竖屏产品宣传片",
                "materials": ["/tmp/demo.mp4"], "duration": 20}})
            plan_payload = json.loads(plan["result"]["content"][0]["text"])
            if len(plan_payload.get("tasks", [])) != 11:
                failures.append(f"plan via MCP wrong: {plan_payload}")

            status = c.request("tools/call", {"name": "ksk_status", "arguments": {}})
            if status["result"].get("isError"):
                failures.append("status tool error")

            bad = c.request("tools/call", {"name": "no_such_tool", "arguments": {}})
            if not bad.get("error") or bad["error"].get("code") != -32601:
                failures.append(f"unknown tool did not return -32601: {bad}")

            ping = c.request("ping")
            if ping.get("result") != {}:
                failures.append(f"ping failed: {ping}")
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            stderr = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
            if "Traceback" in stderr:
                failures.append(f"server stderr traceback: {stderr[-1000:]}")

    if failures:
        print("FAIL", failures)
        return 2
    print("PASS test_ksk_mcp: initialize/tools-list/doctor/capabilities/plan/status/ping/error")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
