#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Real MCP video production test: tools/call ksk_video_produce end-to-end."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
FIXTURES = ROOT / ".ksk" / "test_media" / "promo"


class Client:
    def __init__(self, proc):
        self.proc = proc
        self.next_id = 1

    def request(self, method: str, params: dict | None = None) -> dict:
        msg_id = self.next_id
        self.next_id += 1
        self.proc.stdin.write((json.dumps({
            "jsonrpc": "2.0", "id": msg_id, "method": method,
            "params": params or {},
        }) + "\n").encode())
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(f"server closed while waiting for {method}")
        return json.loads(line.decode())


def main() -> int:
    failures = []
    if not list(FIXTURES.glob("*.mp4")):
        subprocess.run([PY, str(ROOT / "tests" / "make_video_fixtures.py")], check=True,
                       cwd=str(ROOT))
    materials = sorted(str(p) for p in FIXTURES.glob("*.mp4"))
    with tempfile.TemporaryDirectory() as td:
        env = dict(os.environ)
        env["KSK_RUNTIME_DIR"] = td
        env["KSK_DB"] = str(Path(td) / "mcp_video.db")
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.Popen([PY, "-m", "ksk_platform.mcp_server"], cwd=str(ROOT),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env)
        try:
            c = Client(proc)
            c.request("initialize", {"protocolVersion": "2024-11-05",
                                     "clientInfo": {"name": "mcp-video-test", "version": "1"}})
            result = c.request("tools/call", {
                "name": "ksk_video_produce",
                "arguments": {
                    "materials": materials,
                    "goal": "制作10秒竖屏科技产品宣传片，突出快和省",
                    "duration": 10, "aspect": "9:16",
                    "width": 360, "height": 640, "fps": 24,
                    "video_type": "promo", "platform": "douyin",
                    "wait": True,
                },
            })
            payload = result.get("result", {})
            if payload.get("isError"):
                failures.append(f"MCP video tool error: {payload.get('content')}")
            else:
                data = json.loads(payload["content"][0]["text"])
                if data.get("status") != "SUCCEEDED":
                    failures.append(f"MCP video workflow {data.get('status')}")
                tasks = {t["local_task_id"]: t for t in data.get("tasks", [])}
                if tasks.get("video_final", {}).get("status") != "SUCCEEDED":
                    failures.append("MCP video final render did not succeed")
                if tasks.get("video_technical_qc", {}).get("status") != "SUCCEEDED":
                    failures.append("MCP technical QC did not run")
                if tasks.get("video_package", {}).get("status") != "SUCCEEDED":
                    failures.append("MCP package did not run")
                for local_id, checks in (
                    ("video_technical_qc", lambda o: o.get("verdict") == "PASS"),
                    ("video_editorial_qc", lambda o: o.get("delivery_approved") is True
                     and o.get("score", 0) >= 80),
                ):
                    task_id = tasks.get(local_id, {}).get("task_id")
                    if not task_id:
                        failures.append(f"missing MCP task id {local_id}")
                        continue
                    detail = c.request("tools/call", {
                        "name": "ksk_status", "arguments": {"task_id": task_id}})
                    full = json.loads(detail["result"]["content"][0]["text"])
                    if not checks(full.get("output") or {}):
                        failures.append(f"MCP {local_id} output failed: {full.get('output')}")
                print(json.dumps({"workflow_id": data.get("workflow_id"),
                                  "tasks": {k: v["status"] for k, v in tasks.items()}},
                                 ensure_ascii=False, indent=2))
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
                failures.append(f"server traceback: {stderr[-1000:]}")
    if failures:
        print("FAIL", failures)
        return 2
    print("PASS test_ksk_mcp_video: real tools/call ksk_video_produce -> SUCCEEDED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
