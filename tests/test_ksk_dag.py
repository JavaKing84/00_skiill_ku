#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests: DAG scheduling, parallelism, retry, timeout, approval, resume, cancel."""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.dag import WorkflowRunner, validate_plan  # noqa: E402
from ksk_platform.executor import CapabilityExecutor  # noqa: E402
from ksk_platform.registry import Capability  # noqa: E402
from ksk_platform.state import TaskStore, new_id  # noqa: E402


class FakeRegistry:
    def __init__(self, caps: list[Capability]):
        self.caps = {c.id: c for c in caps}

    def get(self, cap_id: str):
        return self.caps.get(cap_id)


def cap(cid: str, func: str, timeout: float = 5.0, retries: int = 1) -> Capability:
    return Capability(
        id=cid, name=cid, domain="test", description="test",
        entrypoint=f"python:tests.dag_helpers:{func}", timeout=timeout,
        retry_policy={"max_retries": retries, "backoff_sec": 0.05},
        status="PASS", runtime_enabled=True,
    )


def make_plan(tasks: list[dict]) -> dict:
    return {"tasks": tasks}


def task(tid: str, cap_id: str, input_data: dict | None = None,
         deps: list[str] | None = None, retries: int = 1, timeout: float = 5.0,
         approval: bool = False) -> dict:
    return {"task_id": tid, "capability_id": cap_id, "name": tid,
            "input": input_data or {}, "depends_on": deps or [],
            "retry_policy": {"max_retries": retries}, "timeout_sec": timeout,
            "max_retries": retries, "approval_required": approval}


def run_case(name: str, tasks: list[dict], caps: list[Capability],
             max_workers: int = 2, before=None, after=None) -> tuple[TaskStore, str, dict, float]:
    store = TaskStore(Path(tmpdir) / f"{name}.db")
    wid = new_id("wf")
    store.create_workflow(name, make_plan(tasks), {"inputs": {}}, workflow_id=wid)
    if before:
        before(store, wid)
    runner = WorkflowRunner(store, FakeRegistry(caps), CapabilityExecutor(FakeRegistry(caps)),
                            Path(tmpdir) / name)
    t0 = time.time()
    status = runner.run(wid, max_workers=max_workers)
    elapsed = time.time() - t0
    if after:
        after(store, wid)
    return store, wid, {"status": status}, elapsed


def main() -> int:
    global tmpdir
    failures = []
    caps = [cap("test.add", "add"), cap("test.slow", "slow"),
            cap("test.fail_once", "fail_once"), cap("test.fail", "always_fail"),
            cap("test.echo", "echo")]
    with tempfile.TemporaryDirectory() as td:
        tmpdir = td

        # 1. dependency + parallel
        store, wid, res, elapsed = run_case("parallel", [
            task("a", "test.slow", {"seconds": 0.4}),
            task("b", "test.slow", {"seconds": 0.4}),
            task("c", "test.add", {"a": 1, "b": 2}, ["a", "b"]),
            task("d", "test.add", {"a": 3, "b": 4}, ["c"]),
        ], caps, max_workers=2)
        if res["status"] != "SUCCEEDED":
            failures.append(f"parallel status {res['status']}")
        if elapsed > 1.1:
            failures.append(f"parallel execution too slow: {elapsed:.2f}s")
        if store.get_task("d")["output"]["sum"] != 7:
            failures.append("dependency output not passed")

        # 2. cycle detection
        bad = make_plan([task("x", "test.echo", deps=["y"]),
                         task("y", "test.echo", deps=["x"])])
        if not validate_plan(bad):
            failures.append("cycle not detected")

        # 3. retry
        store, wid, res, _ = run_case("retry", [
            task("r", "test.fail_once", {"key": "r1"}, retries=2),
        ], caps)
        st = store.get_task("r")
        if st["status"] != "SUCCEEDED" or st["retry_count"] < 1:
            failures.append(f"retry failed: {st['status']} retry={st['retry_count']}")

        # 4. failure blocks downstream
        store, wid, res, _ = run_case("block", [
            task("f", "test.fail", retries=0),
            task("after", "test.echo", deps=["f"]),
        ], caps)
        if store.get_task("f")["status"] != "FAILED":
            failures.append("permanent failure not FAILED")
        if store.get_task("after")["status"] != "BLOCKED":
            failures.append(f"downstream not BLOCKED: {store.get_task('after')['status']}")

        # 5. timeout
        store, wid, res, elapsed = run_case("timeout", [
            task("slow", "test.slow", {"seconds": 2}, timeout=0.3, retries=0),
        ], caps)
        st = store.get_task("slow")
        if st["status"] != "FAILED" or "timed out" not in (st["error"] or ""):
            failures.append(f"timeout not enforced: {st['status']} {st['error']}")
        if elapsed > 1.5:
            failures.append(f"timeout took too long: {elapsed:.2f}s")

        # 6. approval gate
        def approve(store, wid):
            pass
        store, wid, res, _ = run_case("approval", [
            task("a", "test.echo", {"x": 1}, approval=True),
        ], caps)
        if store.get_task("a")["status"] != "WAITING_APPROVAL":
            failures.append(f"approval gate not reached: {store.get_task('a')['status']}")
        store.approve_task("a", "tester")
        runner = WorkflowRunner(store, FakeRegistry(caps), CapabilityExecutor(FakeRegistry(caps)),
                                Path(td) / "approval2")
        runner.run(wid)
        if store.get_task("a")["status"] != "SUCCEEDED":
            failures.append("approved task did not run")

        # 7. pause + resume
        def pause(store, wid):
            store.set_paused(wid, True)
        store, wid, res, _ = run_case("pause", [
            task("a", "test.echo", {"x": 1}),
        ], caps, before=pause)
        if store.get_workflow(wid)["status"] != "PAUSED":
            failures.append("paused workflow did not stay PAUSED")
        store.set_paused(wid, False)
        runner = WorkflowRunner(store, FakeRegistry(caps), CapabilityExecutor(FakeRegistry(caps)),
                                Path(td) / "pause2")
        runner.run(wid, resume=True)
        if store.get_task("a")["status"] != "SUCCEEDED":
            failures.append("paused workflow did not resume")

        # 8. cancel
        def cancel(store, wid):
            store.set_cancelled(wid)
        store, wid, res, _ = run_case("cancel", [
            task("a", "test.slow", {"seconds": 0.1}),
        ], caps, before=cancel)
        if store.get_workflow(wid)["status"] != "CANCELLED":
            failures.append("cancel not reflected")

        # 9. crash recovery: RUNNING task requeued
        store = TaskStore(Path(td) / "crash.db")
        wid = new_id("wf")
        store.create_workflow("crash", make_plan([task("a", "test.echo", {"x": 1})]),
                              {"inputs": {}}, workflow_id=wid)
        store.mark_status("a", "RUNNING", started=True)
        store.reset_for_resume(wid)
        runner = WorkflowRunner(store, FakeRegistry(caps), CapabilityExecutor(FakeRegistry(caps)),
                                Path(td) / "crash")
        runner.run(wid)
        if store.get_task("a")["status"] != "SUCCEEDED":
            failures.append("crash recovery failed")

    if failures:
        print("FAIL", failures)
        return 2
    print("PASS test_ksk_dag: parallel/deps/cycle/retry/block/timeout/approval/pause/resume/cancel/crash")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
