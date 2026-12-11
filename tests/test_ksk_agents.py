#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Four-agent topology, runtime loading and TechRadar persistence tests."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.agents import discover  # noqa: E402
from ksk_platform.design import verify_bundle  # noqa: E402
from ksk_platform.planner import detect_intent  # noqa: E402
from ksk_platform.registry import CapabilityRegistry  # noqa: E402
from ksk_platform.techradar import DEFAULT_DB, ingest_cap, init_db_cap  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


class Ctx:
    def __init__(self, ws: Path):
        self.workspace = ws
        self.workflow_id = "wf_agents"
        self.task_id = "t"

    def output_dir(self, name: str) -> Path:
        path = self.workspace / name
        path.mkdir(parents=True, exist_ok=True)
        return path


def main() -> int:
    registry = CapabilityRegistry()
    report = discover(registry)
    check(report["ok"], f"agent discovery ok ({report['errors'][:2]})")
    check([a["id"] for a in report["agents"]] == ["01", "02", "03", "04"],
          f"agent ids are continuous ({[a['id'] for a in report['agents']]})")
    check(report["numbered_dirs"] == ["01_crawler", "02_video", "03_design", "04_techradar"],
          f"numbered dirs are exactly four ({report['numbered_dirs']})")
    for agent in report["agents"]:
        check(agent["dir_exists"] and agent["skill_exists"] and agent["runtime_count"] >= 1,
              f"{agent['id']} {agent['name']} assets + runtime load "
              f"({agent['runtime_count']} caps)")

    check(verify_bundle()["ok"], "03_design bundle still verifies")
    for cap_id in ("video.publish_check", "crawler.article_json", "design.brief_render",
                   "techradar.init_db", "techradar.ingest"):
        cap = registry.get(cap_id)
        check(cap is not None and cap.executable and cap.status == "PASS",
              f"{cap_id} is registered and executable")
    check(str(DEFAULT_DB).endswith("04_techradar/data/techradar.db"),
          f"TechRadar DB path is correct ({DEFAULT_DB})")

    domains = {
        "抓取这个网站的数据": "crawler",
        "剪辑一段竖屏视频": "video",
        "设计一个展示页面": "design",
        "看看开源项目趋势": "techradar",
    }
    for goal, expected in domains.items():
        got = detect_intent(goal)["domain"]
        check(got == expected, f"planner recognizes {expected} ({got})")

    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        db = ws / "techradar.db"
        init = init_db_cap({"db": str(db)}, Ctx(ws / "init"))
        check(init["ok"] and init["integrity"] == "ok" and init["created"],
              f"techradar DB initialized ({init['integrity']}, {init['tables'][:3]}...)")
        first = ingest_cap({"db": str(db), "url": "https://example.com/a",
                            "title": "Real entry", "summary": "real summary",
                            "source": "manual", "tags": ["test"]}, Ctx(ws / "i1"))
        check(first["result"] == "inserted" and first["entry_id"], "real entry inserted")
        again = ingest_cap({"db": str(db), "url": "https://example.com/a",
                            "title": "Real entry", "summary": "real summary",
                            "source": "manual"}, Ctx(ws / "i2"))
        check(again["result"] == "duplicate" and again["entries"] == 1,
              "duplicate entry is deduplicated")
        check(Path(first["report_path"]).exists(), "ingest report written")

    cli = subprocess.run([sys.executable, "-m", "ksk_platform.cli", "agents"],
                         cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    payload = json.loads(cli.stdout) if cli.returncode == 0 else {}
    check(cli.returncode == 0 and len(payload.get("agents", [])) == 4,
          f"ksk agents CLI reports four agents (exit={cli.returncode})")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_agents: {checks} checks (topology/runtime/techradar DB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
