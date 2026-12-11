#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cross-agent DAG: 01_crawler article -> 03_design brief -> real Chrome check."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.dag import WorkflowRunner  # noqa: E402
from ksk_platform.executor import CapabilityExecutor  # noqa: E402
from ksk_platform.planner import build_plan, detect_intent  # noqa: E402
from ksk_platform.registry import CapabilityRegistry  # noqa: E402
from ksk_platform.state import TaskStore  # noqa: E402

failures: list[str] = []
checks = 0

ARTICLE = (
    "<html><head><title>四 Agent 简报</title></head><body><article><h1>四 Agent 简报</h1>"
    + "<p>" + ("Crawler 抽取正文后交给 Design 生成页面，再由 headless Chrome 截图校验。 " * 12) + "</p>"
    + "<p>" + ("这条链路验证 DAG 的跨 Agent 数据传递，而不是单节点自循环。 " * 10) + "</p>"
    + "</article></body></html>"
)


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def main() -> int:
    registry = CapabilityRegistry()
    intent = detect_intent("抓取并生成网页简报")
    check(intent["domain"] == "brief", f"intent routes to cross-agent brief ({intent['domain']})")

    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        page = ws / "article.html"
        page.write_text(ARTICLE, encoding="utf-8")

        plan = build_plan(intent, {"file": str(page)}, registry)
        ids = [t["task_id"] for t in plan["tasks"]]
        check(ids == ["crawl_article", "design_brief"], f"plan tasks are crawler -> design ({ids})")
        check(plan["tasks"][1]["depends_on"] == ["crawl_article"],
              "design_brief depends on crawl_article")
        check(plan["tasks"][1]["input"]["article"] == {"$ref": "crawl_article"},
              "article output is passed through $ref")

        store = TaskStore(ws / "db.sqlite")
        wid = store.create_workflow("cross agent brief", plan,
                                    {"inputs": plan["inputs"], "budget_usd": 0.1})
        result = WorkflowRunner(store, registry, CapabilityExecutor(registry),
                                ws / "workspaces").run(wid, max_workers=1)
        crawl = (store.get_task("crawl_article") or {}).get("output") or {}
        brief = (store.get_task("design_brief") or {}).get("output") or {}
        check(result == "SUCCEEDED", f"cross-agent DAG succeeds ({result})")
        check(crawl.get("chars", 0) > 200 and crawl.get("title") == "四 Agent 简报",
              f"crawler returned full text ({crawl.get('chars')} chars)")
        check(brief.get("verdict") == "PASS", f"design brief renders PASS ({brief.get('verdict')})")
        check(Path(brief.get("html", "")).exists(), "brief.html exists")
        check(Path((brief.get("render") or {}).get("screenshot", "")).exists(),
              "brief screenshot exists")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_cross_agent: {checks} checks (01 crawler -> 03 design)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
