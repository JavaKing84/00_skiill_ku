#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Agent control-path tests: approval gate, cooperative cancel, time budget,
partial success and illegal state transitions.
"""
from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.agent import AgentStore, CodingAgent, ScriptedModel, Toolbox  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def project(td: Path, slow: bool = False) -> Path:
    proj = td / "proj"
    (proj / "tests").mkdir(parents=True)
    (proj / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    sleep = "\nimport time\ntime.sleep(1.5)\n" if slow else "\n"
    (proj / "tests" / "test_app.py").write_text(
        f"import unittest\nimport app{sleep}\n"
        "class T(unittest.TestCase):\n"
        "    def test_value(self):\n"
        "        self.assertEqual(app.VALUE, 1)\n", encoding="utf-8")
    (proj / "obsolete.txt").write_text("remove me", encoding="utf-8")
    return proj


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        # ---------------------------------------------------------- approval
        proj = project(Path(td))
        store = AgentStore(Path(td) / "a.db")
        agent = CodingAgent(store, Toolbox(proj), ScriptedModel({"goal": "cleanup"}, [
            {"tool": "delete_path", "args": {"path": "obsolete.txt", "reason": "cleanup"},
             "reason": "删除临时文件需要批准"},
            {"tool": "finish", "args": {}, "status": "SUCCEEDED", "reason": "完成"},
        ]))
        rid = agent.create_run("清理临时文件")
        snap = agent.run(rid)
        check(snap["run"]["state"] == "WAITING_APPROVAL", "dangerous tool pauses the run")
        check((proj / "obsolete.txt").exists(), "file still exists before approval")
        snap = agent.approve(rid)
        check(snap["run"]["state"] == "SUCCEEDED", "approval resumes and finishes")
        check(not (proj / "obsolete.txt").exists(), "approved deletion really happened")
        check(snap["run"]["pending_action"] is None, "pending action is cleared")

        # ------------------------------------------------------------- cancel
        proj2 = project(Path(td) / "c", slow=True)
        store2 = AgentStore(Path(td) / "c.db")
        agent2 = CodingAgent(store2, Toolbox(proj2), ScriptedModel({"goal": "loop"}, [
            {"tool": "run_tests", "args": {"target": "tests"}} for _ in range(40)
        ]), max_actions=60)
        rid2 = agent2.create_run("可取消任务")
        result: dict = {}

        def run_it():
            result.update(agent2.run(rid2))

        thread = threading.Thread(target=run_it, daemon=True)
        thread.start()
        time.sleep(0.4)
        agent2.cancel(rid2)
        thread.join(timeout=15)
        check(not thread.is_alive(), "run thread stopped after cancel")
        final = store2.get_run(rid2)
        check(final["state"] == "CANCELLED", f"cancel is real ({final['state']})")
        check(any(e["event"] == "run.cancel_requested" for e in store2.list_events(rid2)),
              "cancel request is recorded as an event")

        # ------------------------------------------------------------ timeout
        proj3 = project(Path(td) / "t", slow=True)
        store3 = AgentStore(Path(td) / "t.db")
        agent3 = CodingAgent(store3, Toolbox(proj3), ScriptedModel({"goal": "slow"}, [
            {"tool": "run_tests", "args": {"target": "tests"}},
            {"tool": "finish", "args": {}, "status": "SUCCEEDED"},
        ]))
        rid3 = agent3.create_run("超时任务", time_budget_sec=1)
        snap3 = agent3.run(rid3)
        check(snap3["run"]["state"] == "TIMED_OUT",
              f"time budget produces TIMED_OUT ({snap3['run']['state']})")

        # ------------------------------------------------------ partial success
        proj4 = project(Path(td) / "p")
        store4 = AgentStore(Path(td) / "p.db")
        agent4 = CodingAgent(store4, Toolbox(proj4), ScriptedModel({"goal": "partial"}, [
            {"tool": "run_tests", "args": {"target": "tests"}},
            {"tool": "finish", "args": {}, "status": "PARTIAL_SUCCESS", "reason": "只完成一部分"},
        ]))
        rid4 = agent4.create_run("部分完成")
        snap4 = agent4.run(rid4)
        check(snap4["run"]["state"] == "PARTIAL_SUCCESS", "PARTIAL_SUCCESS is a distinct state")

        # ------------------------------------------------- illegal transition
        try:
            store4.transition(rid4, "RUNNING")
            check(False, "terminal state must not transition back to RUNNING")
        except ValueError as exc:
            check("illegal transition" in str(exc), f"illegal transition rejected: {exc}")

        # ------------------------------------------------ cancel before start
        proj5 = project(Path(td) / "q")
        store5 = AgentStore(Path(td) / "q.db")
        agent5 = CodingAgent(store5, Toolbox(proj5), ScriptedModel({"goal": "x"}, []))
        rid5 = agent5.create_run("未启动即取消")
        snap5 = agent5.cancel(rid5)
        check(snap5["run"]["state"] == "CANCELLED", "QUEUED run can be cancelled immediately")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_agent_control: {checks} checks (approval/cancel/timeout/partial/state)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
