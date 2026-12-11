"""Global orchestrator: intent -> plan -> persisted DAG -> execution -> status.

Everything user-facing (CLI, MCP, Trae) goes through this object, so there is
one task entry point and one state machine.
"""
from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path
from typing import Any

from .config import (DB_PATH, MODEL_CONFIG_PATH, REGISTRY_PATH, RUNTIME_DIR,
                     WORKSPACE_DIR, doctor as env_doctor, ensure_runtime_dirs)
from .dag import WorkflowRunner, validate_plan
from .executor import CapabilityExecutor
from .planner import build_plan, detect_intent
from .plugin_manager import PluginManager
from .registry import CapabilityRegistry
from .router import ModelRouter
from .state import TaskStore, new_id, wait_for_status


class Orchestrator:
    def __init__(self, *, db_path: str | Path | None = None,
                 registry_path: str | Path | None = None,
                 model_config: str | Path | None = None,
                 workspace_root: str | Path | None = None):
        ensure_runtime_dirs()
        self.store = TaskStore(db_path or DB_PATH)
        self.registry = CapabilityRegistry(registry_path or REGISTRY_PATH)
        self.router = ModelRouter(self.store, model_config or MODEL_CONFIG_PATH)
        self.executor = CapabilityExecutor(self.registry)
        self.runner = WorkflowRunner(self.store, self.registry, self.executor,
                                     Path(workspace_root or WORKSPACE_DIR))
        self.runner.router = self.router
        self.plugins = PluginManager()

    # ------------------------------------------------------------------- plan
    def plan(self, goal: str, inputs: dict | None = None) -> dict:
        inputs = inputs or {}
        intent = detect_intent(goal, inputs)
        plan = build_plan(intent, inputs, self.registry)
        errors = validate_plan(plan, self.registry)
        if errors:
            raise ValueError(f"plan validation failed: {errors}")
        plan["schema"] = "workflow-plan-v2"
        plan["generated_at"] = __import__("datetime").datetime.now().isoformat(timespec="seconds")
        return plan

    def start(self, goal: str, inputs: dict | None = None, *,
              workflow_id: str | None = None, plan: dict | None = None) -> dict:
        inputs = inputs or {}
        plan = plan or self.plan(goal, inputs)
        context_inputs = plan.get("inputs") or inputs
        budget = float(inputs.get("budget_usd", 2.0))
        context = {"inputs": context_inputs, "budget_usd": budget,
                   "requested_inputs": inputs}
        wid = workflow_id or new_id("wf")
        plan = _localize_plan(plan, wid)
        wid = self.store.create_workflow(goal, plan, context, workflow_id=wid)
        wf = self.store.get_workflow(wid)
        return {"workflow_id": wid, "status": wf["status"] if wf else "PENDING",
                "plan": plan}

    def run(self, goal: str, inputs: dict | None = None, *, wait: bool = True,
            max_workers: int = 3) -> dict:
        started = self.start(goal, inputs)
        wid = started["workflow_id"]
        if not wait:
            return {"workflow_id": wid, "status": "PENDING",
                    "note": "workflow persisted; call ksk_resume/run status to execute"}
        status = self.runner.run(wid, max_workers=max_workers)
        return {**self.status(wid), "run_status": status}

    def run_workflow(self, workflow_id: str, *, wait: bool = True,
                     max_workers: int = 3, resume: bool = False) -> dict:
        if not self.store.get_workflow(workflow_id):
            raise KeyError(f"workflow not found: {workflow_id}")
        if not wait:
            return {"workflow_id": workflow_id, "status": "PENDING",
                    "note": "call resume to execute"}
        status = self.runner.run(workflow_id, max_workers=max_workers, resume=resume)
        return {**self.status(workflow_id), "run_status": status}

    def resume(self, workflow_id: str, *, retry_failed: bool = False,
               max_workers: int = 3) -> dict:
        if not self.store.get_workflow(workflow_id):
            raise KeyError(f"workflow not found: {workflow_id}")
        self.store.reset_for_resume(workflow_id, retry_failed=retry_failed)
        status = self.runner.run(workflow_id, max_workers=max_workers)
        return {**self.status(workflow_id), "run_status": status}

    def pause(self, workflow_id: str) -> dict:
        self.runner.pause(workflow_id)
        return self.status(workflow_id)

    def cancel(self, workflow_id: str) -> dict:
        self.runner.cancel(workflow_id)
        return self.status(workflow_id)

    def approve(self, task_id: str, approved_by: str = "user", note: str = "") -> dict:
        self.runner.approve(task_id, approved_by, note)
        return self.status_task(task_id)

    # ------------------------------------------------------------ material swap
    def replace_assets(self, workflow_id: str, replacements: dict[str, str],
                       extra_materials: list[str] | None = None,
                       max_workers: int = 3) -> dict:
        """Swap blocked assets for authorized ones and re-run the workflow.

        Only the ingest input changes; every downstream artifact is recomputed
        from the new catalog.  This is the supported "replace material" path —
        not a new workflow and not a bypass of the rights gate.
        """
        if not self.store.get_workflow(workflow_id):
            raise KeyError(f"workflow not found: {workflow_id}")
        wf = self.store.get_workflow(workflow_id)
        task = next((t for t in self.store.list_tasks(workflow_id)
                     if t["capability_id"] == "video.material_ingest"), None)
        if not task:
            raise ValueError(f"workflow {workflow_id} has no video.material_ingest task")
        # $input references resolve from the workflow context, so the context is
        # the source of truth — not the task input (which stores the reference).
        context_inputs = (wf.get("context") or {}).get("inputs") or {}
        materials = [m for m in (context_inputs.get("materials") or [])
                     if isinstance(m, str) and not m.startswith("$")]
        if not materials:
            raw = task["input"].get("materials")
            if isinstance(raw, list):
                materials = [m for m in raw if isinstance(m, str) and not m.startswith("$")]
        new_materials = [replacements.get(m, m) for m in materials]
        if extra_materials:
            new_materials += [str(Path(m).expanduser().resolve()) for m in extra_materials]
        new_materials = list(dict.fromkeys(new_materials))
        self.store.update_workflow_inputs(
            workflow_id, {"materials": new_materials, "replacements": replacements})
        self.store.reset_workflow_tasks(workflow_id)
        result = self.resume(workflow_id, max_workers=max_workers)
        return {"replaced": replacements, "materials": new_materials, **result}

    def license_report(self, workflow_id: str) -> dict:
        """Rights ledger from the ingest task plus the publish gate result."""
        tasks = {t["capability_id"]: t for t in self.store.list_tasks(workflow_id)}
        ingest = (tasks.get("video.material_ingest") or {}).get("output") or {}
        publish = (tasks.get("video.publish_check") or {}).get("output")
        return {
            "workflow_id": workflow_id,
            "ledger": ingest.get("license_ledger"),
            "excluded_assets": ingest.get("excluded_assets") or [],
            "analysis_errors": ingest.get("analysis_errors") or [],
            "publish_check": publish,
        }

    # ----------------------------------------------------------------- status
    def status(self, workflow_id: str) -> dict:
        wf = self.store.get_workflow(workflow_id)
        if not wf:
            raise KeyError(f"workflow not found: {workflow_id}")
        tasks = self.store.list_tasks(workflow_id)
        return {
            "workflow_id": workflow_id,
            "goal": wf["goal"],
            "status": wf["status"],
            "paused": wf["paused"],
            "cancelled": wf["cancelled"],
            "created_at": wf["created_at"],
            "updated_at": wf["updated_at"],
            "tasks": [self._task_summary(t) for t in tasks],
            "events": self.store.list_events(workflow_id, limit=30),
            "model_stats": self.store.model_stats(workflow_id),
        }

    def status_task(self, task_id: str) -> dict:
        task = self.store.get_task(task_id)
        if not task:
            raise KeyError(f"task not found: {task_id}")
        return self._task_summary(task, full=True)

    @staticmethod
    def _task_summary(t: dict, full: bool = False) -> dict:
        base = {
            "task_id": t["task_id"],
            "local_task_id": t["task_id"].split("__", 1)[-1],
            "capability_id": t["capability_id"],
            "name": t["name"], "status": t["status"],
            "depends_on": t["depends_on"], "retry_count": t["retry_count"],
            "error": t["error"], "started_at": t["started_at"],
            "finished_at": t["finished_at"],
        }
        if full:
            base["input"] = t["input"]
            base["output"] = t["output"]
        else:
            out = t.get("output") or {}
            base["output_keys"] = list(out.keys()) if isinstance(out, dict) else []
        return base

    def list_workflows(self, limit: int = 30) -> list[dict]:
        return [{k: v for k, v in w.items() if k not in ("plan", "context")}
                for w in self.store.list_workflows(limit)]

    # ------------------------------------------------------------- convenience
    def video_produce(self, materials: list[str], goal: str, **kwargs) -> dict:
        wait = bool(kwargs.pop("wait", True))
        max_workers = int(kwargs.pop("max_workers", 3))
        inputs = {"materials": materials, **kwargs}
        return self.run(goal, inputs, wait=wait, max_workers=max_workers)

    def capabilities(self) -> list[dict]:
        return self.registry.health_report()

    def validate_registry(self) -> dict:
        return self.registry.validate()

    def doctor(self) -> dict:
        report = env_doctor()
        report["registry_validation"] = self.registry.validate()
        report["db"] = {"path": str(self.store.db_path), "workflows": len(self.store.list_workflows(1000))}
        report["models"] = self.router.probe()
        ph = self.plugins.health()
        report["plugins"] = {"ok": ph["ok"], "checks": ph["checks"]}
        report["mcp_candidate"] = str(_trae_config_candidate())
        report["ok"] = bool(report.get("ok") and report["registry_validation"]["ok"]
                            and report["db"]["workflows"] >= 0)
        return report

    def model_status(self) -> dict:
        return {"models": self.router.status_report(), "probe": self.router.probe(),
                "stats": self.store.model_stats()}

    def token_stats(self, workflow_id: str | None = None) -> dict:
        return self.store.model_stats(workflow_id)


def _localize_plan(plan: dict, workflow_id: str) -> dict:
    """Prefix task ids with the workflow id so tasks are globally unique.

    Plans use human-friendly ids (``video_ingest``); the database uses
    ``wf_...__video_ingest``.  References and dependencies are rewritten.
    """
    localized = copy.deepcopy(plan)
    mapping = {t["task_id"]: f"{workflow_id}__{t['task_id']}"
               for t in localized.get("tasks", [])}
    for task in localized.get("tasks", []):
        task["task_id"] = mapping[task["task_id"]]
        task["depends_on"] = [mapping.get(d, d) for d in task.get("depends_on", [])]

    def rewrite(value):
        if isinstance(value, dict):
            if set(value.keys()) == {"$ref"}:
                ref = str(value["$ref"])
                first, _, rest = ref.partition(".")
                if first in mapping:
                    return {"$ref": mapping[first] + (f".{rest}" if rest else "")}
                return value
            return {k: rewrite(v) for k, v in value.items()}
        if isinstance(value, list):
            return [rewrite(v) for v in value]
        if isinstance(value, str):
            def repl(m):
                first, rest = m.group(1), m.group(2)
                return "${" + mapping.get(first, first) + "." + rest + "}"
            return re.sub(r"\$\{([A-Za-z0-9_\-]+)\.([A-Za-z0-9_.\-]+)\}", repl, value)
        return value

    for task in localized.get("tasks", []):
        task["input"] = rewrite(task.get("input", {}))
    localized["workflow_id"] = workflow_id
    return localized


def _trae_config_candidate() -> Path:
    """Never modifies the live Trae config; writes a candidate next to the runtime."""
    path = RUNTIME_DIR / "trae_mcp_candidate.json"
    python = __import__("sys").executable
    root = Path(__file__).resolve().parents[1]
    cfg = {
        "mcpServers": {
            "00-skill-ku": {
                "command": python,
                "args": ["-m", "ksk_platform.mcp_server"],
                "cwd": str(root),
                "env": {"KSK_RUNTIME_DIR": str(RUNTIME_DIR),
                        "PYTHONPATH": str(root)},
            }
        }
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _dsh_patch_candidate() -> Path:
    """为 dsh 生成 cordis patch 片段（只写候选，不改线上配置）。

    dsh 的插件树是「bundle 层 + 用户 patch 层」按序合成；把一个外部 MCP 服务
    接进来，正确的位置是用户 patch 层的 `insert` 列表，而不是改 bundle。
    候选文件落在运行时目录，`ksk install-dsh --apply` 才会把它追加到
    `$DSH_HOME/profiles/<profile>/cordis.patch.yml`（幂等 + 备份）。
    """
    path = RUNTIME_DIR / "dsh_patch_candidate.yml"
    python = __import__("sys").executable
    root = Path(__file__).resolve().parents[1]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# 由 `ksk install-dsh` 生成：把 00_skill_ku 的 MCP 工具挂进 dsh。\n"
        "# 追加到 $DSH_HOME/profiles/<profile>/cordis.patch.yml 后重启 dsh 生效。\n"
        "- insert:\n"
        "    - id: mcp-ksk\n"
        "      name: '@deepseek-ai/dsh-mcp-client'\n"
        "      config:\n"
        "        serverName: ksk\n"
        "        transport: stdio\n"
        f"        command: '{python}'\n"
        "        args: ['-m', 'ksk_platform.mcp_server']\n"
        f"        cwd: '{root}'\n",
        encoding="utf-8",
    )
    return path


def install_dsh_patch(profile: str = "web", apply: bool = False) -> dict:
    """把 ksk 的 MCP 配置并入 dsh 的 profile patch 层。"""
    candidate = _dsh_patch_candidate()
    dsh_home = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    target = dsh_home / "profiles" / profile / "cordis.patch.yml"
    report = {"candidate": str(candidate), "target": str(target), "profile": profile}
    if not apply:
        report["note"] = f"not applied; re-run with --apply to append into {target}"
        return report
    if not target.is_file():
        report["error"] = (f"profile patch not found: {target} "
                           f"(is dsh profile '{profile}' initialized?)")
        return report
    current = target.read_text(encoding="utf-8")
    if "id: mcp-ksk" in current:
        report["status"] = "already-present"
        return report
    backup = target.with_name(f"{target.name}.bak.ksk-{int(__import__('time').time())}")
    backup.write_text(current, encoding="utf-8")
    if current and not current.endswith("\n"):
        current += "\n"
    heading = "\n# ── 00_skill_ku MCP 桥（由 ksk install-dsh 追加）──\n"
    target.write_text(current + heading + candidate.read_text(encoding="utf-8"), encoding="utf-8")
    report.update({"status": "applied", "backup": str(backup), "restart_dsh": True})
    return report
