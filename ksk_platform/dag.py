"""DAG workflow scheduler with persistence, retries, pause/resume/cancel.

This is deliberately a small scheduler, not a chain of if/else:
* dependencies are validated acyclically before a workflow is created;
* READY tasks are dispatched concurrently up to ``max_workers``;
* every transition is written to SQLite, so a new process can resume;
* failures retry up to the capability/task policy, then block downstream;
* approval gates stop the DAG at WAITING_APPROVAL.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from .executor import (GAP_BLOCK_PREFIX, CapabilityBlocked, CapabilityExecutor,
                       ExecutionContext, TaskExecutionError, TaskTimeout, resolve_refs)
from .registry import CapabilityRegistry
from .state import ACTIVE, SUCCESS, TERMINAL, TaskStore


class PlanError(ValueError):
    pass


def validate_plan(plan: dict, registry: CapabilityRegistry | None = None) -> list[str]:
    errors: list[str] = []
    tasks = plan.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        return ["plan has no tasks"]
    ids = [t.get("task_id") for t in tasks]
    if any(not i for i in ids):
        errors.append("every task needs task_id")
    if len(ids) != len(set(ids)):
        errors.append("duplicate task_id in plan")
    id_set = set(ids)
    adjacency: dict[str, list[str]] = {}
    for t in tasks:
        tid = t.get("task_id")
        if not t.get("capability_id"):
            errors.append(f"{tid}: missing capability_id")
        deps = t.get("depends_on") or []
        adjacency[tid] = deps
        for d in deps:
            if d not in id_set:
                errors.append(f"{tid}: unknown dependency {d}")
    # cycle detection (Kahn)
    indeg = {tid: 0 for tid in id_set}
    for tid, deps in adjacency.items():
        for d in deps:
            if d in indeg:
                indeg[tid] += 1
    queue = [tid for tid, n in indeg.items() if n == 0]
    seen = 0
    while queue:
        cur = queue.pop()
        seen += 1
        for tid, deps in adjacency.items():
            if cur in deps:
                indeg[tid] -= 1
                if indeg[tid] == 0:
                    queue.append(tid)
    if seen != len(id_set):
        errors.append("dependency cycle detected")
    if registry is not None:
        for t in tasks:
            cap = registry.get(t.get("capability_id", ""))
            if not cap:
                errors.append(f"{t.get('task_id')}: capability '{t.get('capability_id')}' not registered")
            elif not cap.executable:
                errors.append(f"{t.get('task_id')}: capability '{cap.id}' is not runtime-enabled")
    return errors


class WorkflowRunner:
    def __init__(self, store: TaskStore, registry: CapabilityRegistry,
                 executor: CapabilityExecutor, workspace_root: Path):
        self.store = store
        self.registry = registry
        self.executor = executor
        self.workspace_root = Path(workspace_root)
        self._running: dict[str, Future] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ public
    def run(self, workflow_id: str, max_workers: int = 4, resume: bool = False,
            poll_sec: float = 0.25) -> str:
        if resume:
            self.store.reset_for_resume(workflow_id)
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            while True:
                wf = self.store.get_workflow(workflow_id)
                if not wf:
                    raise PlanError(f"workflow not found: {workflow_id}")
                if wf["cancelled"]:
                    self.store.refresh_workflow_status(workflow_id)
                    break
                if wf["paused"]:
                    self.store.refresh_workflow_status(workflow_id)
                    break

                tasks = self.store.list_tasks(workflow_id)
                outputs = {t["task_id"]: t["output"] for t in tasks if t["output"] is not None}
                task_inputs = (wf.get("context") or {}).get("inputs", {})
                self._promote_dependencies(tasks, outputs)
                tasks = self.store.list_tasks(workflow_id)

                ready = [t for t in tasks if t["status"] == "READY"]
                ready = [t for t in ready if t["task_id"] not in self._running]
                ready.sort(key=lambda t: (-int(t["priority"]), int(t["position"])))
                for task in ready:
                    if len(self._running) >= max_workers:
                        break
                    self._dispatch(pool, task, outputs, task_inputs)

                if not self._running:
                    active = [t for t in tasks if t["status"] in ACTIVE]
                    waiting = [t for t in tasks if t["status"] == "WAITING_APPROVAL"]
                    pending = [t for t in tasks if t["status"] in ("PENDING", "READY", "RETRYING")]
                    if waiting:
                        break
                    if active or pending:
                        # dependency deadlock or a stale RUNNING row from a crash
                        time.sleep(poll_sec)
                        continue
                    break

                done, _ = wait(list(self._running.values()), timeout=poll_sec,
                               return_when=FIRST_COMPLETED)
                for fut in done:
                    tid = next((k for k, v in self._running.items() if v is fut), None)
                    if tid:
                        self._running.pop(tid, None)
                    exc = fut.exception()
                    if exc:
                        self.store.record_event(workflow_id, tid, "task.future_error",
                                                {"error": str(exc)}, "ERROR")

                # After completion, recompute status; loop continues.
                self.store.refresh_workflow_status(workflow_id)
                tasks = self.store.list_tasks(workflow_id)
                if all(t["status"] in TERMINAL for t in tasks):
                    break
        return self.store.refresh_workflow_status(workflow_id)

    def pause(self, workflow_id: str) -> None:
        self.store.set_paused(workflow_id, True)

    def resume(self, workflow_id: str) -> str:
        self.store.set_paused(workflow_id, False)
        return self.run(workflow_id, resume=True)

    def cancel(self, workflow_id: str) -> None:
        self.store.set_cancelled(workflow_id)

    def approve(self, task_id: str, approved_by: str = "user", note: str = "") -> None:
        self.store.approve_task(task_id, approved_by, note)

    # ----------------------------------------------------------------- internal
    def _dispatch(self, pool: ThreadPoolExecutor, task: dict, outputs: dict[str, Any],
                  task_inputs: dict[str, Any]) -> None:
        if not self.store.claim_task(task["task_id"]):
            return
        fut = pool.submit(self._run_task, task, outputs, task_inputs)
        self._running[task["task_id"]] = fut

    def _promote_dependencies(self, tasks: list[dict], outputs: dict[str, Any]) -> None:
        by_id = {t["task_id"]: t for t in tasks}
        for task in tasks:
            if task["status"] in ACTIVE:
                continue
            # BLOCKED is re-evaluated: if its upstream later succeeds it must
            # become runnable again.  Other terminal states stay as they are.
            if task["status"] in TERMINAL and task["status"] != "BLOCKED":
                continue
            if (task["status"] == "BLOCKED"
                    and str(task.get("error") or "").startswith(GAP_BLOCK_PREFIX)):
                # Blocked by its own material/rights gap, not by an upstream
                # failure: re-promoting it would re-run the same gap forever.
                continue
            deps = task["depends_on"]
            dep_states = [by_id[d]["status"] for d in deps if d in by_id and by_id[d]["status"] in TERMINAL]
            failed = [by_id[d]["status"] for d in deps
                      if d in by_id and by_id[d]["status"] in {"FAILED", "BLOCKED", "CANCELLED"}]
            if failed:
                if task["optional"]:
                    self.store.mark_status(task["task_id"], "SKIPPED",
                                          error=f"upstream {failed}", finished=True,
                                          trace="task.skipped_upstream")
                else:
                    self.store.mark_status(task["task_id"], "BLOCKED",
                                          error=f"upstream failed: {failed}", finished=True,
                                          trace="task.blocked_upstream")
                continue
            if all(by_id[d]["status"] in SUCCESS for d in deps if d in by_id):
                if task["status"] in ("PENDING", "BLOCKED"):
                    self.store.mark_status(task["task_id"], "READY", clear_error=True,
                                          trace="task.ready")
                if task["approval_required"] and not task["approved"]:
                    current = self.store.get_task(task["task_id"])
                    if current and current["status"] == "READY":
                        self.store.mark_status(task["task_id"], "WAITING_APPROVAL",
                                              trace="task.waiting_approval")

    def _run_task(self, task: dict, outputs: dict[str, Any],
                  task_inputs: dict[str, Any]) -> None:
        task_id = task["task_id"]
        workflow_id = task["workflow_id"]
        cap = self.registry.get(task["capability_id"])
        workspace = self.workspace_root / workflow_id
        workspace.mkdir(parents=True, exist_ok=True)
        ctx = ExecutionContext(workflow_id=workflow_id, task_id=task_id,
                               workspace=workspace, store=self.store,
                               router=getattr(self, "router", None), registry=self.registry)
        max_retries = int(task["max_retries"])
        backoff = float((cap.retry_policy or {}).get("backoff_sec", 0.5)) if cap else 0.5
        attempts = 0
        last_error = ""
        while attempts <= max_retries:
            if attempts > 0:
                self.store.mark_status(task_id, "RETRYING", error=last_error,
                                      trace="task.retrying")
                time.sleep(backoff * attempts)
                if not self.store.claim_task(task_id):
                    return
            input_data: dict[str, Any] = {}
            self.store.mark_status(task_id, "RUNNING", started=True, trace="task.running")
            try:
                if cap is None or not cap.executable:
                    raise TaskExecutionError(f"capability not executable: {task['capability_id']}")
                input_data = resolve_refs(task["input"], outputs, task_inputs)
                self.store.record_event(workflow_id, task_id, "task.input_resolved",
                                        {"keys": list(input_data.keys())})
                result = self.executor.execute(cap, input_data, ctx,
                                               timeout=float(task["timeout_sec"]))
                self.store.mark_status(task_id, "SUCCEEDED", output=result,
                                      finished=True, trace="task.succeeded")
                self.store.record_event(workflow_id, task_id, "task.succeeded",
                                        {"capability": cap.id})
                return
            except CapabilityBlocked as exc:
                # A material/rights gap is not a code failure: keep artifacts,
                # mark BLOCKED and let the workflow wait for new input.
                self.store.mark_status(task_id, "BLOCKED",
                                      error=f"{GAP_BLOCK_PREFIX} {exc}",
                                      finished=True, trace="task.blocked")
                self.store.record_event(workflow_id, task_id, "task.blocked_gap",
                                        {"error": str(exc)}, "WARN")
                return
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                attempts += 1
                self.store.increment_retry(task_id)
                self.store.record_event(workflow_id, task_id, "task.attempt_failed",
                                        {"attempt": attempts, "error": last_error}, "ERROR")
                retryable = self._is_retryable(cap, exc)
                if attempts <= max_retries and retryable:
                    continue
                if cap and cap.fallback:
                    if self._try_fallback(cap, task, ctx, input_data if 'input_data' in locals() else {},
                                          last_error):
                        return
                self.store.mark_status(
                    task_id, "SKIPPED" if task["optional"] else "FAILED",
                    error=last_error, finished=True,
                    trace=("task.skipped_optional_failure" if task["optional"]
                           else "task.failed"))
                return

    @staticmethod
    def _is_retryable(cap, exc: Exception) -> bool:
        policy = (cap.retry_policy if cap else {}) or {}
        non_retryable = policy.get("non_retryable") or []
        name = type(exc).__name__
        if isinstance(exc, ReferenceError):
            return False
        if name in non_retryable:
            return False
        if isinstance(exc, TaskExecutionError) and "invalid input" in str(exc):
            return False
        return True

    def _try_fallback(self, cap, task: dict, ctx: ExecutionContext,
                      input_data: dict, original_error: str) -> bool:
        for fb_id in cap.fallback:
            fb = self.registry.get(str(fb_id))
            if not fb or not fb.executable:
                continue
            try:
                result = self.executor.execute(fb, input_data, ctx,
                                               timeout=float(task["timeout_sec"]))
                result["_fallback_from"] = cap.id
                result["_original_error"] = original_error
                self.store.mark_status(task["task_id"], "SUCCEEDED", output=result,
                                      finished=True, trace="task.fallback_succeeded")
                return True
            except Exception as exc:
                self.store.record_event(task["workflow_id"], task["task_id"],
                                        "task.fallback_failed",
                                        {"fallback": fb_id, "error": str(exc)}, "ERROR")
        return False
