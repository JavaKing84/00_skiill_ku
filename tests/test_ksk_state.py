#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests: SQLite task/workflow state, persistence and recovery."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.state import TaskStore, new_id  # noqa: E402


def plan(prefix: str, n: int = 2) -> dict:
    return {"tasks": [
        {"task_id": f"{prefix}_t{i}", "capability_id": "test.echo",
         "name": f"task {i}", "input": {"i": i},
         "depends_on": [f"{prefix}_t{i - 1}"] if i else [],
         "retry_policy": {"max_retries": 2}}
        for i in range(n)
    ]}


def main() -> int:
    failures = []
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "state.db"
        store = TaskStore(db)
        wid = new_id("wf")
        store.create_workflow("test goal", plan("a"), {"inputs": {"x": 1}}, workflow_id=wid)
        wf = store.get_workflow(wid)
        if not wf or wf["goal"] != "test goal":
            failures.append("workflow not persisted")
        tasks = store.list_tasks(wid)
        if len(tasks) != 2 or tasks[1]["depends_on"] != ["a_t0"]:
            failures.append("tasks/dependencies not persisted")
        if tasks[0]["status"] != "PENDING":
            failures.append("initial status should be PENDING")

        store.mark_status(tasks[0]["task_id"], "READY")
        if not store.claim_task(tasks[0]["task_id"]):
            failures.append("claim_task failed")
        if store.claim_task(tasks[0]["task_id"]):
            failures.append("double claim should fail")
        store.mark_status(tasks[0]["task_id"], "SUCCEEDED", output={"ok": 1},
                          finished=True)
        outputs = store.get_outputs(wid)
        if outputs.get(tasks[0]["task_id"]) != {"ok": 1}:
            failures.append("output not stored")

        # reopen the same DB (simulates process restart)
        store2 = TaskStore(db)
        if store2.get_workflow(wid)["goal"] != "test goal":
            failures.append("workflow lost after reopen")
        if store2.get_task(tasks[0]["task_id"])["status"] != "SUCCEEDED":
            failures.append("task status lost after reopen")

        # crash recovery: RUNNING -> READY
        store2.mark_status(tasks[1]["task_id"], "RUNNING", started=True)
        counts = store2.reset_for_resume(wid)
        if counts["requeued"] != 1:
            failures.append(f"resume requeue count {counts}")
        if store2.get_task(tasks[1]["task_id"])["status"] != "READY":
            failures.append("RUNNING task was not requeued")

        # approval flow
        store2.mark_status(tasks[1]["task_id"], "WAITING_APPROVAL")
        store2.approve_task(tasks[1]["task_id"], "tester", "ok")
        if store2.get_task(tasks[1]["task_id"])["status"] != "READY":
            failures.append("approval did not promote task")

        # pause/cancel flags
        store2.set_paused(wid, True)
        if store2.refresh_workflow_status(wid) != "PAUSED":
            failures.append("pause flag not reflected")
        store2.set_cancelled(wid)
        if store2.get_workflow(wid)["status"] != "CANCELLED":
            failures.append("cancel not reflected")

        # events
        events = store2.list_events(wid)
        if not any(e["event"] == "task.approved" for e in events):
            failures.append("approval event missing")

    if failures:
        print("FAIL", failures)
        return 2
    print("PASS test_ksk_state: persistence/reopen/claim/recovery/approval/pause/cancel")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
