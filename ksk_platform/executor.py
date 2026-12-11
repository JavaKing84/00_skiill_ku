"""Capability execution: Python callables and subprocess adapters.

Existing business scripts stay where they are.  A registry entry can wrap one
with ``entrypoint: subprocess:03_video/scripts/video_qc.py`` plus a command
template, so the runtime calls the real script instead of re-implementing it.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import ROOT, python_exe, resolve_ffmpeg, resolve_ffprobe, tool_env
from .registry import Capability, CapabilityRegistry
from .state import TaskStore


class TaskTimeout(RuntimeError):
    pass


class TaskExecutionError(RuntimeError):
    pass


class CapabilityBlocked(RuntimeError):
    """Raised when a capability cannot proceed for a non-code reason.

    Example: every asset failed the rights gate, so there is nothing to render.
    The scheduler marks the task BLOCKED (not FAILED): artifacts produced so far
    are preserved and the workflow waits for legal material instead of dying.
    """


GAP_BLOCK_PREFIX = "GAP:"


@dataclass
class ExecutionContext:
    workflow_id: str
    task_id: str
    workspace: Path
    store: TaskStore
    router: Any = None
    registry: CapabilityRegistry | None = None
    extras: dict = field(default_factory=dict)

    def log(self, event: str, payload: dict | None = None, level: str = "INFO") -> None:
        self.store.record_event(self.workflow_id, self.task_id, event, payload or {}, level)

    def output_dir(self, name: str) -> Path:
        p = self.workspace / name
        p.mkdir(parents=True, exist_ok=True)
        return p


_REF_DOLLAR = re.compile(r"\$\{([a-zA-Z0-9_\-]+)\.([a-zA-Z0-9_.\-]+)\}")


def _pick(data: Any, dotted: str) -> Any:
    cur = data
    for key in dotted.split("."):
        if isinstance(cur, dict):
            if key not in cur:
                raise ReferenceError(f"cannot resolve '{dotted}': key '{key}' not found")
            cur = cur[key]
        elif isinstance(cur, list):
            cur = cur[int(key)]
        else:
            raise ReferenceError(f"cannot resolve '{dotted}': not a container at '{key}'")
    return cur


def resolve_refs(value: Any, outputs: dict[str, Any], task_inputs: dict[str, Any] | None = None) -> Any:
    """Resolve ``$ref`` objects and ``${task.output.path}`` strings."""
    if isinstance(value, dict):
        if set(value.keys()) == {"$ref"}:
            ref = str(value["$ref"])
            task_id, _, rest = ref.partition(".")
            if task_id not in outputs:
                raise ReferenceError(f"task '{task_id}' has no output yet (ref={ref})")
            if rest.startswith("output."):
                rest = rest[len("output."):]
            elif rest == "output":
                rest = ""
            return _pick(outputs[task_id], rest) if rest else outputs[task_id]
        if set(value.keys()) == {"$input"}:
            ref = str(value["$input"])
            if not task_inputs:
                raise ReferenceError(f"no task input for $input:{ref}")
            return _pick(task_inputs, ref)
        return {k: resolve_refs(v, outputs, task_inputs) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_refs(v, outputs, task_inputs) for v in value]
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            task_id, rest = m.group(1), m.group(2)
            if task_id not in outputs:
                raise ReferenceError(f"task '{task_id}' has no output yet (ref={m.group(0)})")
            return str(_pick(outputs[task_id], rest))
        return _REF_DOLLAR.sub(repl, value)
    return value


def _import_callable(entrypoint: str) -> Callable:
    module_name, func_name = entrypoint.split(":", 1)[1].split(":", 1)
    module = importlib.import_module(module_name)
    fn = getattr(module, func_name, None)
    if not callable(fn):
        raise TaskExecutionError(f"entrypoint not callable: {entrypoint}")
    return fn


def _render_template(value: Any, data: dict) -> Any:
    if isinstance(value, dict):
        return {k: _render_template(v, data) for k, v in value.items()}
    if isinstance(value, list):
        return [_render_template(v, data) for v in value]
    if not isinstance(value, str):
        return value

    def repl(m: re.Match) -> str:
        return str(_pick(data, m.group(1)))

    return re.sub(r"\{([a-zA-Z0-9_.\-]+)\}", repl, value)


class CapabilityExecutor:
    def __init__(self, registry: CapabilityRegistry):
        self.registry = registry

    def execute(self, cap: Capability, input_data: dict, ctx: ExecutionContext,
                timeout: float | None = None) -> dict:
        timeout = float(timeout if timeout is not None else (cap.timeout or 600))
        if cap.plugin_id:
            plugin = (cap.raw or {}).get("_plugin") or {}
            if str(plugin.get("isolation") or "bwrap") != "inprocess":
                from .sandbox import run_plugin_capability
                return run_plugin_capability(cap, input_data, ctx, timeout=timeout)
        if cap.entrypoint and cap.entrypoint.startswith("python:"):
            fn = _import_callable(cap.entrypoint)
            return self._run_python(fn, input_data, ctx, timeout)
        if cap.entrypoint and cap.entrypoint.startswith("subprocess:"):
            return self._run_subprocess(cap, input_data, ctx, timeout)
        if cap.entrypoint and cap.entrypoint.startswith("builtin:"):
            return {"builtin": cap.entrypoint.split(":", 1)[1], "available": True,
                    "note": "internal runtime component; not a business task"}
        raise TaskExecutionError(f"{cap.id}: not executable (entrypoint={cap.entrypoint})")

    def _run_python(self, fn: Callable, input_data: dict, ctx: ExecutionContext,
                    timeout: float) -> dict:
        def call() -> dict:
            try:
                import inspect
                sig = inspect.signature(fn)
                params = list(sig.parameters.values())
                if len(params) >= 2:
                    result = fn(input_data, ctx)
                elif len(params) == 1:
                    result = fn(input_data)
                else:
                    result = fn(**input_data)
            except TypeError as exc:
                raise TaskExecutionError(f"invalid input for capability: {exc}") from exc
            if result is None:
                return {}
            if not isinstance(result, dict):
                return {"result": result}
            return result

        pool = ThreadPoolExecutor(max_workers=1)
        fut = pool.submit(call)
        try:
            result = fut.result(timeout=timeout)
            pool.shutdown(wait=True)
            return result
        except FutureTimeout as exc:
            # Do not block the scheduler waiting for a hung Python callable;
            # it is marked failed and the worker thread is abandoned.
            pool.shutdown(wait=False, cancel_futures=True)
            raise TaskTimeout(f"capability timed out after {timeout}s") from exc

    def _run_subprocess(self, cap: Capability, input_data: dict, ctx: ExecutionContext,
                        timeout: float) -> dict:
        raw = cap.raw
        command = raw.get("command")
        if not command:
            rel = (cap.entrypoint or "").split(":", 1)[1]
            command = ["{python}", str(ROOT / rel)]
        inp_file = ctx.workspace / f"{ctx.task_id}_input.json"
        inp_file.parent.mkdir(parents=True, exist_ok=True)
        inp_file.write_text(json.dumps(input_data, ensure_ascii=False, indent=2), encoding="utf-8")
        rel = (cap.entrypoint or "").split(":", 1)[1]
        data = {
            "python": python_exe(),
            "entrypoint": str(ROOT / rel),
            "workspace": str(ctx.workspace),
            "input": input_data,
            "input_json": str(inp_file),
        }
        try:
            data["ffmpeg"] = resolve_ffmpeg()
            data["ffprobe"] = resolve_ffprobe()
        except Exception:
            data["ffmpeg"] = "ffmpeg"
            data["ffprobe"] = "ffprobe"
        cmd = _render_template(command, data)
        env = tool_env()
        env.update({k: _render_template(v, data) for k, v in (raw.get("env") or {}).items()})
        started = time.time()
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                                  env=env, cwd=str(ctx.workspace))
        except subprocess.TimeoutExpired as exc:
            raise TaskTimeout(f"subprocess timed out after {timeout}s: {' '.join(cmd[:3])}") from exc
        payload = {
            "command": cmd,
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "")[-8000:],
            "stderr": (proc.stderr or "")[-8000:],
            "elapsed_sec": round(time.time() - started, 2),
        }
        output_json = raw.get("output_json")
        artifact = None
        if output_json:
            out_path = Path(_render_template(output_json, data))
            if not out_path.is_absolute():
                out_path = ctx.workspace / out_path
            if out_path.exists():
                try:
                    artifact = json.loads(out_path.read_text(encoding="utf-8"))
                except Exception:
                    artifact = {"raw": out_path.read_text(encoding="utf-8", errors="replace")[:8000]}
                payload["output_json_path"] = str(out_path)
        if proc.returncode != 0 and not raw.get("allow_nonzero"):
            raise TaskExecutionError(
                f"{cap.id} exited {proc.returncode}: {(proc.stderr or proc.stdout)[-800:]}"
            )
        if artifact is not None:
            payload["artifact"] = artifact
        outputs = raw.get("outputs")
        if outputs:
            payload["outputs"] = {
                key: _render_template(tpl, data) for key, tpl in outputs.items()
            }
        return payload
