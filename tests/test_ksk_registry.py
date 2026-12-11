#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit/integration tests: registry is read by runtime, entrypoints exist, health checks."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.config import resolve_ffmpeg, resolve_ffprobe  # noqa: E402
from ksk_platform.orchestrator import Orchestrator  # noqa: E402
from ksk_platform.registry import CapabilityRegistry  # noqa: E402


def main() -> int:
    failures = []
    reg = CapabilityRegistry()
    report = reg.validate()
    if not report["ok"]:
        failures.append(f"registry validation: {report['errors']}")
    if report["capabilities"] < 40:
        failures.append(f"too few capabilities: {report['capabilities']}")
    if report["runtime_capabilities"] < 10:
        failures.append(f"too few runtime capabilities: {report['runtime_capabilities']}")

    for cap_id in ("video.material_ingest", "video.story_brief", "video.shot_select",
                   "video.storyboard", "video.rough_cut", "video.final_render",
                   "video.technical_qc", "video.editorial_qc", "video.package",
                   "video.music_analyze", "video.publish_check", "video.review_revise",
                   "platform.mcp", "platform.dag", "platform.model_router"):
        cap = reg.get(cap_id)
        if not cap:
            failures.append(f"missing capability {cap_id}")
            continue
        if not cap.executable:
            failures.append(f"capability not executable: {cap_id}")
        ok, detail = reg.check_entrypoint(cap)
        if not ok:
            failures.append(f"entrypoint invalid {cap_id}: {detail}")
        okh, detailh = reg.health_check(cap)
        if not okh:
            failures.append(f"health check failed {cap_id}: {detailh}")

    # Prove the registry is actually consumed by planner, not just YAML.
    orch = Orchestrator()
    plan = orch.plan("制作 20 秒竖屏产品宣传片", {"materials": ["dummy.mp4"], "duration": 20})
    if len(plan["tasks"]) != 11:
        failures.append(f"video plan task count {len(plan['tasks'])}")
    if not all(t["capability_id"] in {c.id for c in reg.executables()} for t in plan["tasks"]):
        failures.append("plan references a non-executable capability")

    # Dependency check catches unknown cap.
    dep = reg.dependency_check("video.final_render")
    if not dep["ok"]:
        failures.append(f"dependency check failed: {dep}")

    # BLOCKED capabilities must not be planned as if available; available ones must plan.
    from ksk_platform.techradar import db_status
    radar_ready = db_status(create=False)
    try:
        plan = orch.plan("分析一下技术趋势", {"text": "MCP"})
        if radar_ready["exists"] and radar_ready["entries"] > 0:
            caps = [t.get("capability_id") for t in plan.get("tasks", [])]
            if caps != ["techradar.query"]:
                failures.append(f"ready techradar planned wrong caps: {caps}")
        else:
            failures.append("blocked techradar was planned")
    except ValueError:
        if radar_ready["exists"] and radar_ready["entries"] > 0:
            failures.append("ready techradar was rejected")
    try:
        orch.plan("做一个 PPT 原型", {})
        failures.append("design without html was planned")
    except ValueError:
        pass

    for resolver in (resolve_ffmpeg, resolve_ffprobe):
        try:
            path = resolver()
            if not Path(path).exists():
                failures.append(f"tool path does not exist: {path}")
        except Exception as exc:
            failures.append(f"tool resolution failed: {exc}")

    if failures:
        print("FAIL", failures)
        return 2
    print(f"PASS test_ksk_registry: {report['capabilities']} entries, "
          f"{report['runtime_capabilities']} runtime, plan consumes registry")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
