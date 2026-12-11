"""Agent console: read-only workflow views + token-protected run management.

Endpoints
---------
GET  /                        HTML console (workflows + agent runs)
GET  /api/workflows           workflow snapshot
GET  /api/workflows/<id>/events
GET  /api/agents              agent runs + sandbox/tool/runtime status
POST /api/agents              create a run (token; project root restricted)
GET  /api/agents/<id>         run snapshot (steps + events)
POST /api/agents/<id>/cancel  cooperative cancel (token)
POST /api/agents/<id>/approve approve a pending dangerous action (token)

Management requires ``KSK_CONSOLE_TOKEN`` (or the token passed to the server).
Dangerous tools still pause for approval; cancel is cooperative at action
boundaries — the API reports the real state instead of pretending a running
subprocess was killed.
"""
from __future__ import annotations

import html
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from .agent import AgentStore, CodingAgent, ScriptedModel, Toolbox
from .sandbox import runtime_health
from .state import TaskStore


def snapshot(store: TaskStore, limit: int = 30) -> dict:
    workflows = store.list_workflows(limit=limit) if hasattr(store, "list_workflows") else []
    out = []
    for wf in workflows:
        wid = wf["workflow_id"]
        tasks = store.list_tasks(wid)
        out.append({
            "workflow_id": wid, "goal": wf.get("goal", ""),
            "status": wf.get("status", ""), "created_at": wf.get("created_at", ""),
            "updated_at": wf.get("updated_at", ""),
            "tasks": [{
                "task_id": t["task_id"].split("__", 1)[-1],
                "capability_id": t.get("capability_id", ""),
                "status": t.get("status", ""), "error": t.get("error", ""),
                "depends_on": t.get("depends_on", []), "finished": bool(t.get("finished")),
            } for t in tasks],
        })
    return {"workflows": out, "count": len(out)}


def _render(payload: dict, agents: dict | None = None, console: dict | None = None) -> str:
    rows = []
    for wf in payload["workflows"]:
        tasks = wf["tasks"]
        done = sum(1 for t in tasks if t["status"] in ("SUCCEEDED", "SKIPPED"))
        failed = [t for t in tasks if t["status"] in ("FAILED", "BLOCKED")]
        status_class = "ok" if wf["status"] == "SUCCEEDED" else (
            "bad" if wf["status"] == "FAILED" else "warn")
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
            f"<table><tr><th>任务</th><th>能力</th><th>状态</th><th>错误</th></tr>"
            f"{task_rows}</table></details>")
    agent_rows = []
    for run in (agents or {}).get("runs", []):
        steps = run.get("steps", [])
        agent_rows.append(
            f"<details><summary><b>{html.escape(run['run_id'])}</b> "
            f"<span class='{run['state'].lower()}'>{html.escape(run['state'])}</span> "
            f"· {len(steps)} 步<br><small>{html.escape(run['task'][:120])}</small>"
            f"</summary><p>项目：<code>{html.escape(run['project_root'])}</code></p>"
            f"<p>错误：{html.escape(run.get('error') or '-')}</p>"
            f"<table><tr><th>#</th><th>工具</th><th>结果</th><th>错误类型</th></tr>"
            + "".join(f"<tr><td>{s['idx']}</td>"
                      f"<td>{html.escape(str(s['action'].get('tool', '')))}</td>"
                      f"<td>{'OK' if s['result'].get('ok') else 'FAIL'}</td>"
                      f"<td>{html.escape(str(s['result'].get('error_type') or ''))}</td></tr>"
                      for s in steps)
            + "</table></details>")
    console = console or {}
    body = "".join(rows) or "<p>暂无工作流。运行 <code>ksk run ...</code> 后再刷新。</p>"
    agent_body = "".join(agent_rows) or "<p>暂无 Agent 任务。</p>"
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="5">
<title>00_skill_ku · Agent 控制台</title>
<style>
body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:24px;background:#0f1115;color:#e6e6e6}}
h1{{font-size:18px}} h2{{font-size:15px;margin-top:28px}} small{{color:#9aa0a6}}
table{{border-collapse:collapse;width:100%;margin:8px 0 16px}}
th,td{{border-bottom:1px solid #2a2f3a;padding:6px 8px;font-size:13px;text-align:left}}
details{{border:1px solid #2a2f3a;border-radius:8px;padding:10px;margin-bottom:10px}}
summary{{cursor:pointer}} .ok,.succeeded{{color:#4ade80}} .bad,.failed{{color:#f87171}}
.warn,.blocked,.waiting_approval{{color:#fbbf24}} .running{{color:#60a5fa}}
.pending,.queued,.ready{{color:#9aa0a6}} code{{background:#1b1f27;padding:2px 6px;border-radius:4px}}
</style></head><body>
<h1>00_skill_ku · Agent 控制台</h1>
<p><small>工作流 {payload['count']} 个 · Agent 任务 {(agents or {}).get('count', 0)} 个 ·
只读视图每 5 秒刷新 · JSON: <code>/api/workflows</code> · <code>/api/agents</code> ·
管理接口需要 Token</small></p>
<h2>工作流</h2>{body}
<h2>Agent 任务</h2>{agent_body}
<h2>运行时</h2><pre>{html.escape(json.dumps(console, ensure_ascii=False, indent=2)[:2000])}</pre>
</body></html>"""


class _Handler(BaseHTTPRequestHandler):
    store: TaskStore | None = None
    agent_store: AgentStore | None = None
    agent: CodingAgent | None = None
    token: str = ""
    allowed_roots: list[Path] = []
    allow_scripted: bool = False
    lock = threading.Lock()
    agents: dict = {}

    def log_message(self, *args):
        pass

    # ------------------------------------------------------------------ utils
    def _authorized(self) -> bool:
        if not self.token:
            return False
        header = self.headers.get("X-KSK-Token", "")
        query = parse_qs(urlparse(self.path).query).get("token", [""])[0]
        return header == self.token or query == self.token

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    def _send(self, code: int, payload: dict, ctype: str = "application/json; charset=utf-8"):
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode() \
            if ctype.startswith("application/json") else str(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _agents_payload(self) -> dict:
        runs = []
        for run in self.agent_store.list_runs(20):
            runs.append({**run, "steps": self.agent_store.list_steps(run["run_id"])[-20:]})
        return {"runs": runs, "count": len(runs),
                "allow_scripted": self.allow_scripted,
                "runtime": runtime_health()}

    # -------------------------------------------------------------------- GET
    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/api/workflows") and "/events" in path:
            wid = path.split("/")[3]
            if not self.store.get_workflow(wid):
                return self._send(404, {"error": "workflow not found"})
            return self._send(200, {"events": self.store.list_events(wid)})
        if path == "/api/workflows":
            return self._send(200, snapshot(self.store))
        if path == "/api/agents":
            return self._send(200, self._agents_payload())
        if path.startswith("/api/agents/"):
            run_id = path.split("/")[3]
            if not self.agent_store.get_run(run_id):
                return self._send(404, {"error": "run not found"})
            return self._send(200, self.agent.snapshot(run_id))
        agents = self._agents_payload()
        console = {"allow_scripted": self.allow_scripted, "runtime": runtime_health(),
                   "auth_required": bool(self.token)}
        page = _render(snapshot(self.store), agents, console)
        self._send(200, page, "text/html; charset=utf-8")

    # ------------------------------------------------------------------- POST
    def do_POST(self):
        path = urlparse(self.path).path
        if not self._authorized():
            return self._send(401, {"error": "missing or invalid console token"})
        body = self._body()
        if path == "/api/agents":
            root = Path(str(body.get("project_root") or "")).expanduser().resolve()
            if not root.exists() or not any(root.is_relative_to(p) for p in self.allowed_roots):
                return self._send(403, {"error": "project_root is outside allowed roots",
                                        "allowed_roots": [str(p) for p in self.allowed_roots]})
            actions = body.get("scripted_actions") or []
            model = None
            if actions:
                if not self.allow_scripted:
                    return self._send(403, {"error": "scripted models are disabled; "
                                                     "configure an LLM instead"})
                model = ScriptedModel(body.get("plan") or {"goal": body.get("task", "")},
                                      actions)
            toolbox = Toolbox(root)
            agent = CodingAgent(self.agent_store, toolbox, model)
            run_id = agent.create_run(str(body.get("task") or "web task"),
                                      metadata={"source": "web-console"},
                                      max_iterations=int(body.get("max_iterations", 6)),
                                      time_budget_sec=int(body.get("time_budget_sec", 120)))
            with self.lock:
                self.agents[run_id] = agent
            threading.Thread(target=agent.run, args=(run_id,), daemon=True).start()
            return self._send(200, {"run_id": run_id, "state": "QUEUED"})
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "agents" \
                and parts[3] in ("cancel", "approve"):
            run_id = parts[2]
            if not self.agent_store.get_run(run_id):
                return self._send(404, {"error": "run not found"})
            agent = self.agents.get(run_id, self.agent)
            if parts[3] == "cancel":
                return self._send(200, agent.cancel(run_id))
            if not body.get("confirm"):
                return self._send(400, {"error": "approval requires {\"confirm\": true}"})
            return self._send(200, agent.approve(run_id))
        return self._send(404, {"error": "unknown endpoint"})


def make_server(store: TaskStore, host: str = "127.0.0.1", port: int = 8787, *,
                token: str | None = None, agent_store: AgentStore | None = None,
                allowed_roots: list[str | Path] | None = None,
                allow_scripted: bool | None = None) -> ThreadingHTTPServer:
    token = token if token is not None else os.environ.get("KSK_CONSOLE_TOKEN", "")
    roots = [Path(p).expanduser().resolve() for p in
             (allowed_roots or [Path(__file__).resolve().parents[1]])]
    handler = type("Handler", (_Handler,), {
        "store": store,
        "agent_store": agent_store or AgentStore(),
        "agent": None,
        "token": token,
        "allowed_roots": roots,
        "agents": {},
        "allow_scripted": (os.environ.get("KSK_ALLOW_SCRIPTED") == "1"
                           if allow_scripted is None else allow_scripted),
    })
    # one CodingAgent per request would lose scripted model state; bind one agent
    # whose store is shared and whose toolbox root is the first allowed root.
    handler.agent = CodingAgent(handler.agent_store, Toolbox(roots[0]),
                                model=None, max_actions=60)
    return ThreadingHTTPServer((host, port), handler)


def serve(store: TaskStore, host: str = "127.0.0.1", port: int = 8787,
          block: bool = True, token: str | None = None) -> ThreadingHTTPServer:
    server = make_server(store, host, port, token=token)
    if block:
        print(f"dashboard: http://{host}:{server.server_address[1]}/  (Ctrl+C 退出)")
        server.serve_forever()
    else:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
