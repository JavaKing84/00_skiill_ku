#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Coding agent E2E: a real bug fix in a real temp project.

The model is a scripted test double; every edit, test run, git diff and state
transition is real.  Results are intentionally NOT presented as LLM autonomy.
"""
from __future__ import annotations

import sys
import tempfile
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


def make_project(td: Path) -> Path:
    import subprocess
    proj = td / "proj"
    (proj / "tests").mkdir(parents=True)
    (proj / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (proj / "tests" / "test_calc.py").write_text(
        "import unittest\nimport calc\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(calc.add(2, 3), 5)\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    for cmd in (["add", "-A"],
                ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"]):
        subprocess.run(["git", *cmd], cwd=proj, check=True)
    return proj


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        proj = make_project(Path(td))
        store = AgentStore(Path(td) / "agent.db")
        box = Toolbox(proj)
        plan = {"goal": "修复 add 的返回值", "steps": ["复现", "修复", "验证"],
                "reason": "测试断言 2+3=5"}
        actions = [
            {"tool": "run_tests", "args": {"framework": "unittest", "target": "tests"},
             "reason": "先复现失败"},
            {"tool": "edit", "args": {"path": "calc.py", "old": "return a - b",
                                      "new": "return a + b + 1"},
             "reason": "第一次尝试（故意错误）"},
            {"tool": "run_tests", "args": {"target": "tests"}, "reason": "验证第一次尝试"},
            {"tool": "edit", "args": {"path": "calc.py", "old": "return a + b + 1",
                                      "new": "return a + b"},
             "reason": "根据失败结果修正"},
            {"tool": "run_tests", "args": {"target": "tests"}, "reason": "回归验证"},
            {"tool": "git_diff", "args": {}, "reason": "收集改动"},
            {"tool": "finish", "args": {}, "status": "SUCCEEDED", "reason": "测试通过"},
        ]
        agent = CodingAgent(store, box, ScriptedModel(plan, actions), max_actions=20)
        run_id = agent.create_run("修复 calc.add 让 tests 通过",
                                  metadata={"demo": "scripted-model"}, max_iterations=8)
        snap = agent.run(run_id)
        run = snap["run"]
        check(run["state"] == "SUCCEEDED", f"E2E bug fix succeeded ({run['state']})")
        check("return a + b" in (proj / "calc.py").read_text(), "file is really fixed")
        test_steps = [s for s in snap["steps"] if s["action"].get("tool") == "run_tests"]
        check(len(test_steps) == 3, f"three real test runs ({len(test_steps)})")
        check(any(s["result"].get("output", {}).get("passed") is False for s in test_steps),
              "at least one iteration observed a real failing test")
        check(any(s["result"].get("output", {}).get("passed") is True for s in test_steps),
              "final iteration observed a real passing test")
        diff_steps = [s for s in snap["steps"] if s["action"].get("tool") == "git_diff"]
        check(diff_steps and "+    return a + b" in diff_steps[0]["result"]["output"]["diff"],
              "agent collected a real git diff")
        states = [e["payload"].get("to") for e in snap["events"] if e["event"] == "run.state"]
        check(states[:1] == ["PLANNING"] and "RUNNING" in states and states[-1] == "SUCCEEDED",
              f"state machine events are recorded: {states}")
        check(len(store.list_steps(run_id)) >= 8, "every action is persisted as a step")

        # ------------------------------------------------- unrecoverable failure
        proj2 = Path(td) / "proj2"
        proj2.mkdir()
        (proj2 / "broken.py").write_text("VALUE = 1\n", encoding="utf-8")
        (proj2 / "test_broken.py").write_text(
            "import unittest\nimport broken\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(broken.VALUE, 2)\n", encoding="utf-8")
        store2 = AgentStore(Path(td) / "agent2.db")
        agent2 = CodingAgent(store2, Toolbox(proj2), ScriptedModel(
            {"goal": "无法修复"}, [
                {"tool": "run_tests", "args": {"target": "."}},
                {"tool": "run_tests", "args": {"target": "."}},
                {"tool": "finish", "args": {}, "status": "SUCCEEDED", "reason": "谎称成功"},
            ]), max_actions=10)
        rid2 = agent2.create_run("修复 broken", max_iterations=4)
        snap2 = agent2.run(rid2)
        check(snap2["run"]["state"] == "FAILED",
              "claiming success while tests fail is rejected as FAILED")
        check("claimed success" in (snap2["run"]["error"] or ""),
              f"error names the reason: {snap2['run']['error']}")

        # ------------------------------------------------------- no model fails
        store3 = AgentStore(Path(td) / "agent3.db")
        agent3 = CodingAgent(store3, Toolbox(proj2), None)
        rid3 = agent3.create_run("没有模型")
        snap3 = agent3.run(rid3)
        check(snap3["run"]["state"] == "FAILED" and "no model" in snap3["run"]["error"],
              "no model -> explicit FAILED, not a fake success")

        # -------------------------------------------------------------- resume
        store4 = AgentStore(Path(td) / "agent4.db")
        proj4 = make_project(Path(td) / "p4")
        agent4 = CodingAgent(store4, Toolbox(proj4), ScriptedModel(
            {"goal": "resume"}, [
                {"tool": "edit", "args": {"path": "calc.py", "old": "return a - b",
                                          "new": "return a + b"}},
                {"tool": "run_tests", "args": {"target": "tests"}},
                {"tool": "finish", "args": {}, "status": "SUCCEEDED"},
            ]))
        rid4 = agent4.create_run("断点恢复")
        store4.update_run(rid4, observation={"plan": {"goal": "resume"}, "history": []})
        store4.transition(rid4, "PLANNING")
        store4.transition(rid4, "RUNNING")
        snap4 = agent4.resume(rid4)
        check(snap4["run"]["state"] == "SUCCEEDED", "resume from persisted RUNNING works")
        check(any(e["event"] == "run.state" and e["payload"].get("reason") == "resume"
                  for e in snap4["events"]), "resume is recorded as an event")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_agent_runtime: {checks} checks (real fix + rejection + no-model + resume)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
