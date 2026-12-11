#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tool-level tests: schema validation, path jail, permissions, idempotent edits,
git tools and failure analysis.  No model involved.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.agent.tools import Toolbox  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def make_project(td: Path) -> Path:
    proj = td / "proj"
    (proj / "tests").mkdir(parents=True)
    (proj / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (proj / "tests" / "test_calc.py").write_text(
        "import unittest\nimport calc\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(calc.add(2, 3), 5)\n", encoding="utf-8")
    (proj / ".env").write_text("SECRET=1", encoding="utf-8")
    return proj


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        proj = make_project(Path(td))
        box = Toolbox(proj)

        # schema
        r = box.call("read", {})
        check(not r.ok and r.error_type == "invalid_args", "missing required arg rejected")
        r = box.call("read", {"path": "calc.py", "bogus": 1})
        check(not r.ok and r.error_type == "invalid_args", "unknown arg rejected")
        r = box.call("read", {"path": "calc.py", "limit": "ten"})
        check(not r.ok and r.error_type == "invalid_args", "wrong type rejected")
        r = box.call("nope", {})
        check(not r.ok and r.error_type == "invalid_args", "unknown tool rejected")

        # path jail
        r = box.call("read", {"path": "../outside.txt"})
        check(not r.ok and r.error_type == "permission_denied", "read outside root denied")
        r = box.call("edit", {"path": "../outside.txt", "old": "a", "new": "b"})
        check(not r.ok and r.error_type == "permission_denied", "write outside root denied")
        r = box.call("read", {"path": ".env"})
        check(not r.ok and r.error_type == "permission_denied", "secret file protected")
        r = box.call("read", {"path": ".git/config"})
        check(not r.ok and r.error_type == "permission_denied", ".git direct access denied")

        # permission enforcement
        readonly = Toolbox(proj, permissions={"read"})
        r = readonly.call("edit", {"path": "calc.py", "old": "a - b", "new": "a + b"})
        check(not r.ok and r.error_type == "permission_denied",
              "write tool requires write permission")
        r = readonly.call("run_tests", {})
        check(not r.ok and r.error_type == "permission_denied",
              "exec tool requires exec permission")

        # read / search / structure
        r = box.call("read", {"path": "calc.py"})
        check(r.ok and "return a - b" in "\n".join(r.output["lines"]), "read returns numbered lines")
        r = box.call("search", {"query": "calc"})
        check(r.ok and "calc.py" in r.output["files"], "search finds files by name")
        r = box.call("search", {"query": "test_", "contains": "assertEqual"})
        check(r.ok and r.output["count"] == 1, "search filters by content")
        r = box.call("structure", {"depth": 2})
        check(r.ok and any("tests/" in e for e in r.output["entries"]), "structure lists dirs")

        # idempotent edit
        r = box.call("edit", {"path": "calc.py", "old": "return a - b", "new": "return a + b"})
        check(r.ok and r.output["changed"], "edit applies the change")
        r = box.call("edit", {"path": "calc.py", "old": "return a - b", "new": "return a + b"})
        check(r.ok and r.output["already_applied"], "re-applying the same edit is a no-op")
        r = box.call("edit", {"path": "calc.py", "old": "not present", "new": "x"})
        check(not r.ok and r.error_type == "invalid_args", "missing old text is rejected")

        # tests + failure analysis
        r = box.call("run_tests", {"framework": "unittest", "target": "tests", "timeout": 60})
        check(r.ok and r.output["passed"], "run_tests executes unittest and reports pass")
        r = box.call("analyze_failure", {"text": (
            "FAIL: test_add (tests.test_calc.T.test_add)\n"
            '  File "/tmp/proj/tests/test_calc.py", line 6, in test_add\n'
            "AssertionError: -1 != 5\n")})
        check(r.ok and r.output["failed_tests"] == ["tests.test_calc.T.test_add"],
              "failure analysis finds failing test id")
        check(r.output["locations"][0]["line"] == 6, "failure analysis finds file/line")

        # git tools
        import subprocess
        subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
        subprocess.run(["git", "add", "-A"], cwd=proj, check=True)
        r = box.call("git_status", {})
        check(r.ok and any("calc.py" in line for line in r.output["status"]),
              "git_status shows the project files")
        (proj / "calc.py").write_text("def add(a, b):\n    return a * b\n", encoding="utf-8")
        r = box.call("git_diff", {})
        check(r.ok and "+    return a * b" in r.output["diff"], "git_diff shows the change")

        # approval gate
        target = proj / "obsolete.txt"
        target.write_text("x", encoding="utf-8")
        r = box.call("delete_path", {"path": "obsolete.txt", "reason": "cleanup"})
        check(not r.ok and r.error_type == "approval_required", "delete needs approval")
        check(target.exists(), "delete did not run before approval")
        r = box.call("delete_path", {"path": "obsolete.txt", "reason": "cleanup"}, approved=True)
        check(r.ok and not target.exists(), "approved delete executes")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_agent_tools: {checks} checks (schema/jail/permissions/edit/"
          "tests/git/approval)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
