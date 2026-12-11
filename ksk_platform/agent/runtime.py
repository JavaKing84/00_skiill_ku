"""Coding agent loop: Plan -> Act -> Observe -> Evaluate -> Replan.

The runtime is real: it edits files, runs tests, persists every step and stops
for approvals.  The model layer is an interface; without credentials the caller
must supply a scripted model, and results are then labelled as a test double
(never as "an LLM developed this autonomously").
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from .state import AgentStore, TERMINAL
from .tools import Toolbox


class ModelUnavailable(RuntimeError):
    pass


class AgentModel(Protocol):
    def plan(self, task: str, structure: dict) -> dict: ...
    def next_action(self, observation: dict) -> dict: ...


class ScriptedModel:
    """Deterministic test double: replays a fixed action list."""

    def __init__(self, plan: dict, actions: list[dict]):
        self._plan = plan
        self._actions = list(actions)
        self.index = 0

    def plan(self, task: str, structure: dict) -> dict:
        return self._plan

    def next_action(self, observation: dict) -> dict:
        if self.index >= len(self._actions):
            return {"tool": "finish", "args": {}, "reason": "script exhausted"}
        action = self._actions[self.index]
        self.index += 1
        return dict(action)


class CodingAgent:
    def __init__(self, store: AgentStore, toolbox: Toolbox, model: AgentModel | None = None,
                 max_actions: int = 30):
        self.store = store
        self.toolbox = toolbox
        self.model = model
        self.max_actions = max_actions

    # ------------------------------------------------------------------ API
    def create_run(self, task: str, *, metadata: dict | None = None,
                   max_iterations: int = 6, time_budget_sec: int = 180) -> str:
        return self.store.create_run(task, self.toolbox.root, metadata=metadata,
                                     max_iterations=max_iterations,
                                     time_budget_sec=time_budget_sec)

    def run(self, run_id: str, *, approved: bool = False) -> dict:
        run = self.store.get_run(run_id)
        if not run:
            raise KeyError(f"run not found: {run_id}")
        if run["state"] in TERMINAL:
            return self.snapshot(run_id)
        if run["state"] == "WAITING_APPROVAL":
            if not approved:
                return self.snapshot(run_id)
            return self._loop(run_id, approved_action=run.get("pending_action"))
        return self._loop(run_id)

    def approve(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if not run or run["state"] != "WAITING_APPROVAL":
            raise ValueError("run is not waiting for approval")
        return self.run(run_id, approved=True)

    def cancel(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if not run:
            raise KeyError(f"run not found: {run_id}")
        if run["state"] in TERMINAL:
            return self.snapshot(run_id)
        self.store.request_cancel(run_id)
        if run["state"] in ("QUEUED", "PLANNING", "WAITING_APPROVAL"):
            self.store.transition(run_id, "CANCELLED", {"reason": "operator cancel"})
        return self.snapshot(run_id)

    def resume(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if not run:
            raise KeyError(f"run not found: {run_id}")
        if run["state"] in TERMINAL:
            return self.snapshot(run_id)
        self.store.transition(run_id, "RUNNING", {"reason": "resume"})
        return self._loop(run_id)

    def snapshot(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        return {"run": run, "steps": self.store.list_steps(run_id),
                "events": self.store.list_events(run_id)}

    # ---------------------------------------------------------------- loop
    def _loop(self, run_id: str, approved_action: dict | None = None) -> dict:
        run = self.store.get_run(run_id)
        observation = run.get("observation") or {}
        if not observation.get("plan"):
            self.store.transition(run_id, "PLANNING")
            if self.model is None:
                self.store.transition(run_id, "FAILED",
                                      {"reason": "no model configured"})
                self.store.update_run(run_id, error="no model configured; "
                                                    "supply an LLM or a scripted model")
                return self.snapshot(run_id)
            try:
                plan = self.model.plan(run["task"], self.toolbox._structure(depth=2))
            except Exception as exc:  # noqa: BLE001
                self.store.transition(run_id, "FAILED", {"reason": "plan failed"})
                self.store.update_run(run_id, error=f"plan failed: {exc}")
                return self.snapshot(run_id)
            observation["plan"] = plan
            observation["history"] = []
            self.store.update_run(run_id, observation=observation)
            self.store.add_step(run_id, 0, {"tool": "plan", "args": {}},
                                {"ok": True, "output": plan}, "PLAN")
            self.store.transition(run_id, "RUNNING")
        elif run["state"] == "WAITING_APPROVAL":
            self.store.transition(run_id, "RUNNING", {"reason": "approved"})
        elif run["state"] == "PLANNING":
            self.store.transition(run_id, "RUNNING")

        steps = self.store.list_steps(run_id)
        idx = (steps[-1]["idx"] if steps else 0) + 1
        actions = 0

        if approved_action:
            idx = self._execute(run_id, idx, approved_action, observation, approved=True)
            self.store.update_run(run_id, pending_action=None, iteration=idx)
            actions += 1

        while actions < self.max_actions:
            if self.store.is_cancelled(run_id):
                self.store.transition(run_id, "CANCELLED", {"reason": "cancel flag"})
                return self.snapshot(run_id)
            if self._deadline_passed(run_id):
                self.store.transition(run_id, "TIMED_OUT", {"reason": "time budget"})
                self.store.update_run(run_id, error="time budget exceeded")
                return self.snapshot(run_id)

            try:
                action = self.model.next_action(observation) if self.model else None
            except Exception as exc:  # noqa: BLE001
                self.store.transition(run_id, "FAILED", {"reason": "model error"})
                self.store.update_run(run_id, error=f"model error: {exc}")
                return self.snapshot(run_id)
            if not action:
                self.store.transition(run_id, "FAILED", {"reason": "no action"})
                self.store.update_run(run_id, error="model returned no action")
                return self.snapshot(run_id)

            tool = str(action.get("tool") or "")
            if tool == "finish":
                return self._finish(run_id, action, observation)

            spec = self.toolbox._tools.get(tool)
            if spec and spec.requires_approval:
                self.store.update_run(run_id, pending_action=action,
                                      observation=observation)
                self.store.transition(run_id, "WAITING_APPROVAL",
                                      {"tool": tool, "reason": action.get("reason", "")})
                return self.snapshot(run_id)

            idx = self._execute(run_id, idx, action, observation, approved=False)
            actions += 1
            self.store.update_run(run_id, iteration=idx, observation=observation)

        self.store.transition(run_id, "FAILED", {"reason": "max iterations"})
        self.store.update_run(run_id, error=f"stopped after {actions} actions without finish")
        return self.snapshot(run_id)

    def _execute(self, run_id: str, idx: int, action: dict, observation: dict,
                 *, approved: bool) -> int:
        tool = str(action.get("tool") or "")
        args = action.get("args") or {}
        result = self.toolbox.call(tool, args, approved=approved)
        self.store.add_step(run_id, idx, action, result.to_dict(),
                            "OK" if result.ok else result.error_type.upper())
        observation["last_result"] = result.to_dict()
        observation.setdefault("history", []).append({
            "tool": tool, "ok": result.ok, "error_type": result.error_type,
            "reason": action.get("reason", ""),
        })
        observation["history"] = observation["history"][-20:]
        if tool == "run_tests" and result.ok:
            observation["tests_passed"] = bool(result.output.get("passed"))
            observation["tests_exit_code"] = result.output.get("exit_code")
            observation["failure_analysis"] = self.toolbox.call(
                "analyze_failure", {}).output
        self.store.update_run(run_id, observation=observation)
        return idx + 1

    def _finish(self, run_id: str, action: dict, observation: dict) -> dict:
        requested = str(action.get("status") or "").upper()
        tests_passed = observation.get("tests_passed")
        last_idx = (self.store.list_steps(run_id)[-1]["idx"]
                    if self.store.list_steps(run_id) else 0)
        if requested == "SUCCEEDED" and tests_passed is False:
            self.store.add_step(run_id, last_idx + 1, action,
                                {"ok": False, "error_type": "invalid_state",
                                 "error": "tests failed; success rejected"}, "REJECTED")
            self.store.transition(run_id, "FAILED",
                                  {"reason": "cannot succeed while tests fail"})
            self.store.update_run(run_id, error="model claimed success but the last test run failed")
            return self.snapshot(run_id)
        status = requested if requested in ("SUCCEEDED", "PARTIAL_SUCCESS", "FAILED") else (
            "SUCCEEDED" if tests_passed else "FAILED")
        self.store.add_step(run_id, last_idx + 1, action,
                            {"ok": status != "FAILED", "output": {"status": status}},
                            "FINISH")
        self.store.transition(run_id, status, {"reason": action.get("reason", "")})
        self.store.update_run(run_id, error=action.get("error") or
                              ("" if status != "FAILED" else "finished without passing tests"))
        return self.snapshot(run_id)

    def _deadline_passed(self, run_id: str) -> bool:
        run = self.store.get_run(run_id)
        try:
            deadline = datetime.fromisoformat(run["deadline"])
        except Exception:
            return False
        return datetime.now(timezone.utc) > deadline
