#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dashboard tests: the read-only entry must reflect real persisted state."""
from __future__ import annotations

import http.client
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.agent import AgentStore  # noqa: E402
from ksk_platform.state import TaskStore  # noqa: E402
from ksk_platform.webui import make_server, snapshot  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        store = TaskStore(Path(td) / "db.sqlite")
        plan = {"workflow_type": "demo", "inputs": {}, "tasks": [{
            "task_id": "alpha", "capability_id": "demo.word_count", "name": "alpha",
            "depends_on": [], "input": {}, "timeout": 10, "max_retries": 0,
            "fallback": [], "optional": False, "approval_required": False,
        }]}
        wid = store.create_workflow("演示任务：统计文本", plan, {"inputs": {}})
        store.mark_status(f"{wid}__alpha", "SUCCEEDED", output={"chars": 3}, finished=True)

        snap = snapshot(store)
        check(snap["count"] == 1 and snap["workflows"][0]["workflow_id"] == wid,
              "snapshot reads the persisted workflow")
        check(snap["workflows"][0]["tasks"][0]["task_id"] == "alpha",
              "task ids are shown without the workflow prefix")

        server = make_server(store, "127.0.0.1", 0,
                             agent_store=AgentStore(Path(td) / "agent.db"),
                             allowed_roots=[Path(td)])
        port = server.server_address[1]
        import threading
        threading.Thread(target=server.serve_forever, daemon=True).start()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/workflows")
        resp = conn.getresponse()
        body = json.loads(resp.read())
        check(resp.status == 200 and body["count"] == 1, "JSON endpoint returns 200 + data")
        check(body["workflows"][0]["status"] == "PENDING"
              or body["workflows"][0]["status"], "workflow status is included")

        conn.request("GET", "/")
        resp = conn.getresponse()
        page = resp.read().decode()
        check(resp.status == 200 and wid in page, "HTML page renders the workflow")
        check("Agent 控制台" in page and "/api/workflows" in page,
              "page is self-describing and links the JSON API")
        check("Bearer" not in page and "api_key" not in page.lower(),
              "page does not expose credentials")

        conn.close()
        server.shutdown()

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_webui: {checks} checks (snapshot/JSON/HTML)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
