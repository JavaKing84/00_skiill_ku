#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Design capability tests: verified bundle + real Chrome render checks + DAG run."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.dag import WorkflowRunner  # noqa: E402
from ksk_platform.design import (huashu_render_check_cap, huashu_status_cap,  # noqa: E402
                                 verify_bundle)
from ksk_platform.executor import CapabilityExecutor  # noqa: E402
from ksk_platform.planner import build_plan, detect_intent  # noqa: E402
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


GOOD = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>核心能力</title>
<style>body{font-size:16px;background:#101418;color:#f5f5f5;padding:40px}
h1{font-size:48px;letter-spacing:-1px}</style></head>
<body><h1>爬虫 · 视频 · 设计 · 情报</h1><p>四个核心能力。</p>
<img src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='70'%3E%3Crect width='120' height='70' fill='%232f81f7'/%3E%3C/svg%3E" alt="示意图">
</body></html>"""

BAD = '<html><body><div style="font-size:10px">x</div></body></html>'


class Ctx:
    def __init__(self, ws: Path):
        self.workspace = ws
        self.workflow_id = "wf_design"
        self.task_id = "t"

    def output_dir(self, name: str) -> Path:
        path = self.workspace / name
        path.mkdir(parents=True, exist_ok=True)
        return path


def main() -> int:
    bundle = verify_bundle()
    check(bundle["ok"], f"vendored huashu-design verifies ({bundle['files']} files)")
    check(bundle["version"].lstrip("v") == "3.4.2" and bundle["skill_version"] == "3.4.2",
          f"canonical version is 3.4.2 ({bundle['version']})")

    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        good = ws / "good.html"
        good.write_text(GOOD, encoding="utf-8")
        bad = ws / "bad.html"
        bad.write_text(BAD, encoding="utf-8")

        status = huashu_status_cap({}, Ctx(ws / "s"))
        check(status["ok"] and Path(status["report_path"]).exists(),
              "status capability writes a bundle report")

        passed = huashu_render_check_cap({"html": str(good)}, Ctx(ws / "r"))
        check(passed["verdict"] == "PASS" and passed["red"] == 0,
              f"good page renders PASS (visual={passed['visual']})")
        check(Path(passed["render"]["screenshot"]).exists(), "screenshot really exists")
        check(passed["static"]["title"] == "核心能力" and passed["static"]["viewport"],
              "static audit reads title/viewport")

        failed = huashu_render_check_cap({"html": str(bad)}, Ctx(ws / "b"))
        codes = {f["code"] for f in failed["findings"]}
        check(failed["verdict"] == "FAIL", "bad page is rejected")
        check({"missing_title", "missing_viewport", "tiny_font"} <= codes,
              f"bad page findings include structural issues: {sorted(codes)}")

        # real DAG run through planner -> registry -> executor
        registry = CapabilityRegistry()
        intent = detect_intent("设计一个展示页面并检查渲染", {"html": str(good)})
        plan = build_plan(intent, {"html": str(good), "width": 1280, "height": 800}, registry)
        check([t["task_id"] for t in plan["tasks"]] == ["design_status", "design_render"],
              "design plan has status -> render")
        store = TaskStore(ws / "db.sqlite")
        wid = store.create_workflow("design dag", plan,
                                    {"inputs": plan["inputs"], "budget_usd": 0.1})
        result = WorkflowRunner(store, registry, CapabilityExecutor(registry),
                                ws / "workspaces").run(wid, max_workers=1)
        render_task = store.get_task("design_render")
        output = (render_task or {}).get("output") or {}
        check(result == "SUCCEEDED", f"design DAG succeeds ({result})")
        check(output.get("verdict") == "PASS" and output.get("bundle") is True,
              "DAG render report is PASS and bundle verified")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_design: {checks} checks (bundle/render/DAG)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
