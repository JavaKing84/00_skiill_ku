#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Partial-failure semantics: an optional task that fails must not fail the
workflow, but it must be visible as PARTIAL_SUCCESS, not as a clean SUCCESS.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.dag import WorkflowRunner  # noqa: E402
from ksk_platform.executor import CapabilityExecutor  # noqa: E402
from ksk_platform.registry import CapabilityRegistry  # noqa: E402
from ksk_platform.state import TaskStore  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def cap_entry(cap_id: str) -> dict:
    return {
        "id": cap_id, "name": cap_id, "domain": "test", "description": "test",
        "entrypoint": "python:ksk_fail_mod:boom",
        "input_schema": {}, "output_schema": {},
        "dependencies": [], "required_plugins": [], "required_models": [],
        "permissions": [], "timeout": 10,
        "retry_policy": {"max_retries": 0},
        "fallback": [],
        "health_check": {"type": "python_import", "module": "ksk_fail_mod"},
        "acceptance_tests": ["tests/test_ksk_partial.py"],
        "status": "PASS", "runtime": {"enabled": True},
    }


def run_plan(store: TaskStore, registry: CapabilityRegistry, ws: Path,
             optional: bool, task_id: str) -> str:
    plan = {"workflow_type": "test", "inputs": {}, "tasks": [{
        "task_id": task_id, "capability_id": "fail.boom", "name": "boom",
        "depends_on": [], "input": {}, "timeout": 10, "max_retries": 0,
        "fallback": [], "optional": optional, "approval_required": False,
    }]}
    wid = store.create_workflow("partial failure", plan, {"inputs": {}})
    return WorkflowRunner(store, registry, CapabilityExecutor(registry), ws).run(wid)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        module = Path(td) / "ksk_fail_mod.py"
        module.write_text(
            "def boom(input_data, ctx):\n"
            "    raise RuntimeError('injected failure')\n", encoding="utf-8")
        sys.path.insert(0, td)
        registry_path = Path(td) / "registry.yaml"
        registry_path.write_text(yaml.safe_dump(
            {"version": 1, "capabilities": [cap_entry("fail.boom")]}), encoding="utf-8")
        registry = CapabilityRegistry(registry_path)
        store = TaskStore(Path(td) / "db.sqlite")

        status = run_plan(store, registry, Path(td) / "ws", optional=True,
                          task_id="boom_optional")
        row = store.get_task("boom_optional")
        check(status == "PARTIAL_SUCCESS", f"optional failure -> PARTIAL_SUCCESS ({status})")
        check(row["status"] == "SKIPPED" and "injected failure" in (row["error"] or ""),
              f"optional task is SKIPPED with the real error ({row['status']})")

        status = run_plan(store, registry, Path(td) / "ws2", optional=False,
                          task_id="boom_required")
        row = store.get_task("boom_required")
        check(status == "FAILED", f"required failure -> FAILED ({status})")
        check(row["status"] == "FAILED", "required task is FAILED")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_partial: {checks} checks (optional/required failure semantics)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
