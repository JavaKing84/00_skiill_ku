"""MCP stdio server (JSON-RPC 2.0).

Implements the MCP ``initialize`` / ``tools/list`` / ``tools/call`` surface over
newline-delimited stdio.  Logs go to stderr only; stdout is protocol-only.

Run: python -m ksk_platform.mcp_server
"""
from __future__ import annotations

import json
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, Callable

from .config import RUNTIME_DIR
from .orchestrator import Orchestrator, _trae_config_candidate

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "00-skill-ku-platform"
SERVER_VERSION = "2.3.0"


def _jsonable(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _tool(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required or [],
            "additionalProperties": True,
        },
    }


TOOLS = [
    _tool("ksk_doctor", "检查运行时、注册表、FFmpeg、数据库、模型与插件健康状态", {}),
    _tool("ksk_capabilities", "列出能力注册表与真实健康检查结果", {
        "domain": {"type": "string", "description": "可选：video/crawler/techradar/platform"},
    }),
    _tool("ksk_plan", "识别意图并生成可执行 DAG 计划（不执行）", {
        "goal": {"type": "string"},
        "materials": {"type": "array", "items": {"type": "string"}},
        "duration": {"type": "number"},
        "aspect": {"type": "string"},
        "video_type": {"type": "string"},
    }, ["goal"]),
    _tool("ksk_run", "统一任务入口：规划并执行工作流；wait=false 时后台执行", {
        "goal": {"type": "string"},
        "materials": {"type": "array", "items": {"type": "string"}},
        "duration": {"type": "number"},
        "aspect": {"type": "string"},
        "video_type": {"type": "string"},
        "audience": {"type": "string"},
        "style": {"type": "string"},
        "script": {"type": "string"},
        "platform": {"type": "string"},
        "bgm": {"type": "object"},
        "wait": {"type": "boolean", "default": True},
        "max_workers": {"type": "integer", "default": 3},
    }, ["goal"]),
    _tool("ksk_video_produce", "视频生产：素材理解→Story Brief→选镜→Storyboard→EDL→粗剪→精剪→双层 QC", {
        "materials": {"type": "array", "items": {"type": "string"}},
        "goal": {"type": "string"},
        "duration": {"type": "number"},
        "aspect": {"type": "string", "default": "9:16"},
        "video_type": {"type": "string"},
        "audience": {"type": "string"},
        "style": {"type": "string"},
        "script": {"type": "string"},
        "platform": {"type": "string"},
        "bgm": {"type": "object"},
        "wait": {"type": "boolean", "default": True},
    }, ["materials", "goal"]),
    _tool("ksk_video_analyze", "只分析素材：镜头/音频/质量档案，未知项保持 UNKNOWN", {
        "materials": {"type": "array", "items": {"type": "string"}},
    }, ["materials"]),
    _tool("ksk_status", "查询工作流/任务状态、事件与模型统计", {
        "workflow_id": {"type": "string"},
        "task_id": {"type": "string"},
    }),
    _tool("ksk_resume", "恢复暂停/中断/失败的工作流；可重试失败任务", {
        "workflow_id": {"type": "string"},
        "retry_failed": {"type": "boolean", "default": False},
        "wait": {"type": "boolean", "default": True},
    }, ["workflow_id"]),
    _tool("ksk_pause", "暂停工作流调度（运行中的任务会收尾）", {
        "workflow_id": {"type": "string"},
    }, ["workflow_id"]),
    _tool("ksk_cancel", "取消工作流", {"workflow_id": {"type": "string"}}, ["workflow_id"]),
    _tool("ksk_approve", "批准需要人工审核的任务，使其继续", {
        "task_id": {"type": "string"}, "note": {"type": "string"},
    }, ["task_id"]),
    _tool("ksk_model_status", "模型路由、配置状态、真实 /models 探测与费用统计", {}),
    _tool("ksk_plugin_list", "插件目录与安装/健康状态", {}),
    _tool("ksk_plugin_check", "检查单个插件依赖、权限与健康", {"plugin_id": {"type": "string"}},
          ["plugin_id"]),
    _tool("ksk_plugin_refresh", "从 GitHub API 刷新插件星标/维护状态/许可证", {
        "plugin_ids": {"type": "array", "items": {"type": "string"}},
    }),
]


class MCPServer:
    def __init__(self, orch: Orchestrator | None = None):
        self.orch = orch or Orchestrator()
        self._bg: list[threading.Thread] = []
        self.tools: dict[str, Callable[[dict], Any]] = {
            "ksk_doctor": self.t_doctor,
            "ksk_capabilities": self.t_capabilities,
            "ksk_plan": self.t_plan,
            "ksk_run": self.t_run,
            "ksk_video_produce": self.t_video_produce,
            "ksk_video_analyze": self.t_video_analyze,
            "ksk_status": self.t_status,
            "ksk_resume": self.t_resume,
            "ksk_pause": self.t_pause,
            "ksk_cancel": self.t_cancel,
            "ksk_approve": self.t_approve,
            "ksk_model_status": self.t_model_status,
            "ksk_plugin_list": self.t_plugin_list,
            "ksk_plugin_check": self.t_plugin_check,
            "ksk_plugin_refresh": self.t_plugin_refresh,
        }

    # ------------------------------------------------------------------ tools
    def t_doctor(self, args: dict) -> dict:
        return self.orch.doctor()

    def t_capabilities(self, args: dict) -> dict:
        domain = args.get("domain")
        caps = self.orch.capabilities()
        if domain:
            caps = [c for c in caps if c.get("domain") == domain]
        return {"count": len(caps), "capabilities": caps}

    def t_plan(self, args: dict) -> dict:
        return self.orch.plan(args["goal"], args)

    def t_run(self, args: dict) -> dict:
        wait = bool(args.pop("wait", True))
        started = self.orch.start(args["goal"], args)
        wid = started["workflow_id"]
        if wait:
            return self.orch.run_workflow(wid, wait=True)
        self._background(wid)
        return {"workflow_id": wid, "status": "RUNNING",
                "note": "running in background; query ksk_status"}

    def t_video_produce(self, args: dict) -> dict:
        materials = args.get("materials") or []
        goal = args.get("goal") or "制作视频"
        wait = bool(args.pop("wait", True))
        payload = {k: v for k, v in args.items() if k not in ("materials", "goal")}
        if wait:
            return self.orch.video_produce(materials, goal, wait=True, **payload)
        started = self.orch.start(goal, {"materials": materials, **payload})
        wid = started["workflow_id"]
        self._background(wid)
        return {"workflow_id": wid, "status": "RUNNING",
                "note": "video production running in background; query ksk_status"}

    def t_video_analyze(self, args: dict) -> dict:
        from .video.materials import analyze_materials, public_shot_catalog
        out = RUNTIME_DIR / "workspaces" / "_analysis"
        result = analyze_materials(args.get("materials") or [], out / "frames")
        report = {
            "summary": {"files": len(result["materials"]),
                        "shots": sum(m["shot_count"] for m in result["materials"]),
                        "total_duration": result["total_duration"]},
            "errors": result["errors"],
            "catalog": public_shot_catalog(result["materials"]),
        }
        p = out / "materials_api.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        report["report_path"] = str(p)
        return report

    def t_status(self, args: dict) -> dict:
        if args.get("task_id"):
            return self.orch.status_task(args["task_id"])
        if args.get("workflow_id"):
            return self.orch.status(args["workflow_id"])
        return {"workflows": self.orch.list_workflows(20)}

    def t_resume(self, args: dict) -> dict:
        wid = args["workflow_id"]
        retry = bool(args.get("retry_failed", False))
        wait = bool(args.pop("wait", True))
        if wait:
            return self.orch.resume(wid, retry_failed=retry)
        self.orch.store.reset_for_resume(wid, retry_failed=retry)
        self._background(wid)
        return {"workflow_id": wid, "status": "RUNNING", "note": "resumed in background"}

    def t_pause(self, args: dict) -> dict:
        return self.orch.pause(args["workflow_id"])

    def t_cancel(self, args: dict) -> dict:
        return self.orch.cancel(args["workflow_id"])

    def t_approve(self, args: dict) -> dict:
        return self.orch.approve(args["task_id"], note=args.get("note", ""))

    def t_model_status(self, args: dict) -> dict:
        return self.orch.model_status()

    def t_plugin_list(self, args: dict) -> dict:
        return {"plugins": self.orch.plugins.list(), "conflicts": self.orch.plugins.conflicts()}

    def t_plugin_check(self, args: dict) -> dict:
        return self.orch.plugins.info(args["plugin_id"])

    def t_plugin_refresh(self, args: dict) -> dict:
        return self.orch.plugins.refresh_metadata(args.get("plugin_ids"))

    def _background(self, workflow_id: str) -> None:
        t = threading.Thread(target=self.orch.run_workflow, args=(workflow_id,),
                             kwargs={"wait": True}, daemon=True)
        t.start()
        self._bg.append(t)

    # --------------------------------------------------------------- protocol
    def handle(self, msg: dict) -> dict | None:
        method = msg.get("method")
        msg_id = msg.get("id")
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {
                "protocolVersion": msg.get("params", {}).get("protocolVersion", PROTOCOL_VERSION),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            }}
        if method in ("notifications/initialized", "initialized"):
            return None
        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": []}}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"prompts": []}}
        if method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            fn = self.tools.get(name)
            if not fn:
                return self._error(msg_id, -32601, f"unknown tool: {name}")
            try:
                result = fn(args)
                return {"jsonrpc": "2.0", "id": msg_id, "result": {
                    "content": [{"type": "text",
                                 "text": json.dumps(_jsonable(result), ensure_ascii=False,
                                                    indent=2)}],
                    "isError": False,
                }}
            except Exception as exc:
                return {"jsonrpc": "2.0", "id": msg_id, "result": {
                    "content": [{"type": "text",
                                 "text": json.dumps({"error": f"{type(exc).__name__}: {exc}",
                                                     "traceback": traceback.format_exc()[-1500:]},
                                                    ensure_ascii=False, indent=2)}],
                    "isError": True,
                }}
        return self._error(msg_id, -32601, f"method not found: {method}")

    @staticmethod
    def _error(msg_id: Any, code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": code, "message": message}}

    def serve(self, stdin=None, stdout=None) -> int:
        stdin = stdin or sys.stdin.buffer
        stdout = stdout or sys.stdout.buffer
        while True:
            line = stdin.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            if line.lower().startswith(b"content-length:"):
                try:
                    length = int(line.split(b":", 1)[1].strip())
                except Exception:
                    continue
                while True:
                    header = stdin.readline()
                    if not header or header.strip() == b"":
                        break
                raw = stdin.read(length)
            else:
                raw = line
            try:
                msg = json.loads(raw.decode("utf-8"))
            except Exception:
                print(f"MCP parse error: {raw[:200]!r}", file=sys.stderr)
                continue
            if isinstance(msg, list):
                # JSON-RPC batch
                responses = [r for r in (self.handle(m) for m in msg) if r]
                if responses:
                    self._send(stdout, responses)
                continue
            response = self.handle(msg)
            if response is not None:
                self._send(stdout, response)
        return 0

    @staticmethod
    def _send(stdout, payload: Any) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        stdout.write(data + b"\n")
        stdout.flush()


def main() -> int:
    print(f"{SERVER_NAME} {SERVER_VERSION} MCP stdio server starting", file=sys.stderr)
    _trae_config_candidate()
    return MCPServer().serve()


if __name__ == "__main__":
    raise SystemExit(main())
