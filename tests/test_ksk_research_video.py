#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Four-agent DAG: TechRadar -> Crawler -> Design -> Video (plan only)."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.dag import WorkflowRunner  # noqa: E402
from ksk_platform.executor import CapabilityExecutor  # noqa: E402
from ksk_platform.planner import build_plan, detect_intent  # noqa: E402
from ksk_platform.registry import CapabilityRegistry  # noqa: E402
from ksk_platform.state import TaskStore  # noqa: E402

failures: list[str] = []
checks = 0
PORT = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, body: str, ctype: str = "text/html; charset=utf-8", code: int = 200):
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/search/repositories"):
            repo_url = f"http://127.0.0.1:{PORT}/repo/demo"
            payload = {"total_count": 1, "items": [{
                "full_name": "demo/research-video", "html_url": repo_url,
                "description": "research video demo", "stargazers_count": 42,
                "forks_count": 3, "updated_at": "2026-12-01T00:00:00Z",
                "language": "Python", "topics": ["agent"],
            }]}
            self._send(json.dumps(payload), "application/json")
        elif self.path.startswith("/repo/demo"):
            body = ("<html><head><title>四 Agent 情报</title></head><body><article><p>"
                    + ("这是一个真实抽取的公开仓库介绍页面，用于验证跨 Agent 数据传递。 " * 80)
                    + "</p></article></body></html>")
            self._send(body)
        else:
            self._send("not found", "text/plain", 404)


def main() -> int:
    global PORT
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    PORT = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{PORT}"

    registry = CapabilityRegistry()
    intent = detect_intent("技术情报做成视频")
    check(intent["domain"] == "research_video",
          f"intent routes to research_video ({intent['domain']})")

    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        plan = build_plan(intent, {"query": "agent", "limit": 1, "base_url": base,
                                   "db": str(ws / "radar.db"), "duration": 30,
                                   "aspect": "9:16"}, registry)
        ids = [t["task_id"] for t in plan["tasks"]]
        check(ids == ["radar_collect", "crawl_article", "design_brief", "video_plan"],
              f"four-agent plan order ({ids})")
        deps = {t["task_id"]: t["depends_on"] for t in plan["tasks"]}
        check(deps["crawl_article"] == ["radar_collect"]
              and deps["design_brief"] == ["crawl_article"]
              and deps["video_plan"] == ["design_brief"], "dependencies chain across agents")

        store = TaskStore(ws / "db.sqlite")
        wid = store.create_workflow("research video", plan,
                                    {"inputs": plan["inputs"], "budget_usd": 0.1})
        result = WorkflowRunner(store, registry, CapabilityExecutor(registry),
                                ws / "spaces").run(wid, max_workers=1)
        outputs = {t: ((store.get_task(t) or {}).get("output") or {})
                   for t in ids}
        check(result == "SUCCEEDED", f"four-agent DAG succeeds ({result})")
        check(outputs["radar_collect"].get("inserted") == 1
              and outputs["radar_collect"].get("top_url"),
              f"TechRadar persisted and exposed top_url ({outputs['radar_collect'].get('top_url')})")
        check(outputs["crawl_article"].get("chars", 0) > 200,
              f"Crawler extracted article text ({outputs['crawl_article'].get('chars')} chars)")
        check(outputs["design_brief"].get("verdict") == "PASS",
              f"Design brief passed Chrome check ({outputs['design_brief'].get('verdict')})")
        video = outputs["video_plan"]
        check(video.get("plan_only") is True and video.get("status") == "PLAN_ONLY"
              and video.get("render") is False,
              f"Video stays plan-only ({video.get('status')}, render={video.get('render')})")
        total = round(sum(s["duration"] for s in video.get("segments", [])), 1)
        check(total == 30.0 and len(video.get("segments", [])) == 4,
              f"video segments cover the requested duration ({total}s)")

    server.shutdown()
    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for item in failures:
            print("  -", item)
        return 2
    print(f"\nPASS test_ksk_research_video: {checks} checks "
          "(04 techradar -> 01 crawler -> 03 design -> 02 video plan)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
