"""Minimal read-only operations dashboard (stdlib only).

No frontend build, no third-party web framework: one HTML page that lists
workflows, their task DAG state, failures and delivered artifacts.  This is the
"show the system" entry for demos; actions stay in the CLI/MCP.
"""
from __future__ import annotations

import html
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .state import TaskStore


def snapshot(store: TaskStore, limit: int = 30) -> dict:
    workflows = store.list_workflows(limit=limit) if hasattr(store, "list_workflows") else []
    if not workflows:
        workflows = []
    out = []
    for wf in workflows:
        wid = wf["workflow_id"]
        tasks = store.list_tasks(wid)
        out.append({
            "workflow_id": wid,
            "goal": wf.get("goal", ""),
            "status": wf.get("status", ""),
            "created_at": wf.get("created_at", ""),
            "updated_at": wf.get("updated_at", ""),
            "tasks": [{
                "task_id": t["task_id"].split("__", 1)[-1],
                "capability_id": t.get("capability_id", ""),
                "status": t.get("status", ""),
                "error": t.get("error", ""),
                "depends_on": t.get("depends_on", []),
                "finished": bool(t.get("finished")),
            } for t in tasks],
        })
    return {"workflows": out, "count": len(out)}


def _render(payload: dict) -> str:
    rows = []
    for wf in payload["workflows"]:
        tasks = wf["tasks"]
        done = sum(1 for t in tasks if t["status"] in ("SUCCEEDED", "SKIPPED"))
        failed = [t for t in tasks if t["status"] in ("FAILED", "BLOCKED")]
        status_class = "ok" if wf["status"] == "SUCCEEDED" else (
            "bad" if wf["status"] in ("FAILED",) else "warn")
        task_rows = "".join(
            f"<tr><td>{html.escape(t['task_id'])}</td>"
            f"<td>{html.escape(t['capability_id'])}</td>"
            f"<td class='{t['status'].lower()}'>{html.escape(t['status'])}</td>"
            f"<td>{html.escape(str(t['error'] or ''))[:160]}</td></tr>"
            for t in tasks)
        rows.append(
            f"<details><summary><b>{html.escape(wf['workflow_id'])}</b> "
            f"<span class='{status_class}'>{html.escape(wf['status'])}</span> "
            f"· {done}/{len(tasks)} 完成"
            + (f" · <span class='bad'>{len(failed)} 异常</span>" if failed else "")
            + f"<br><small>{html.escape(wf['goal'][:120])}</small></summary>"
            f"<table><tr><th>任务</th><th>能力</th><th>状态</th><th>错误</th></tr>{task_rows}</table>"
            "</details>")
    body = "".join(rows) or "<p>暂无工作流。运行 <code>ksk run ...</code> 后再刷新。</p>"
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="5">
<title>00_skill_ku · Agent 控制台</title>
<style>
body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:24px;background:#0f1115;color:#e6e6e6}}
h1{{font-size:18px}} small{{color:#9aa0a6}} table{{border-collapse:collapse;width:100%;margin:8px 0 16px}}
th,td{{border-bottom:1px solid #2a2f3a;padding:6px 8px;font-size:13px;text-align:left}}
details{{border:1px solid #2a2f3a;border-radius:8px;padding:10px;margin-bottom:10px}}
summary{{cursor:pointer}} .ok{{color:#4ade80}} .bad{{color:#f87171}} .warn{{color:#fbbf24}}
.succeeded{{color:#4ade80}} .failed{{color:#f87171}} .blocked{{color:#fbbf24}}
.running{{color:#60a5fa}} .pending,.ready{{color:#9aa0a6}}
code{{background:#1b1f27;padding:2px 6px;border-radius:4px}}
</style></head><body>
<h1>00_skill_ku · Agent 控制台</h1>
<p><small>共 {payload['count']} 个工作流 · 只读 · 每 5 秒刷新 · JSON: <code>/api/workflows</code></small></p>
{body}</body></html>"""


class _Handler(BaseHTTPRequestHandler):
    store: TaskStore | None = None

    def log_message(self, *args):
        pass

    def do_GET(self):
        payload = snapshot(self.store)
        if self.path.startswith("/api/workflows"):
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode()
            ctype = "application/json; charset=utf-8"
        else:
            body = _render(payload).encode()
            ctype = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def make_server(store: TaskStore, host: str = "127.0.0.1", port: int = 8787) -> ThreadingHTTPServer:
    handler = type("Handler", (_Handler,), {"store": store})
    return ThreadingHTTPServer((host, port), handler)


def serve(store: TaskStore, host: str = "127.0.0.1", port: int = 8787,
          block: bool = True) -> ThreadingHTTPServer:
    server = make_server(store, host, port)
    if block:
        print(f"dashboard: http://{host}:{server.server_address[1]}/  (Ctrl+C 退出)")
        server.serve_forever()
    else:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
