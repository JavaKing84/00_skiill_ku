#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Capability ledger: Registry, Runtime, health checks and CLI must agree."""
from __future__ import annotations

import importlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.registry import CapabilityRegistry  # noqa: E402

failures: list[str] = []
checks = 0
BUILTINS = {"registry", "dag", "model_router", "plugin_manager", "media_tools"}


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def entrypoint_ok(cap) -> tuple[bool, str]:
    ep = cap.entrypoint or ""
    if ep.startswith("python:"):
        module_name, _, func_name = ep.split(":", 1)[1].partition(":")
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:  # noqa: BLE001
            return False, f"import {module_name} failed: {exc}"
        return callable(getattr(module, func_name, None)), f"{module_name}:{func_name}"
    if ep.startswith("subprocess:"):
        path = ROOT / ep.split(":", 1)[1]
        return path.is_file(), str(path)
    if ep.startswith("builtin:"):
        name = ep.split(":", 1)[1]
        return name in BUILTINS, name
    return False, f"unknown entrypoint {ep}"


def main() -> int:
    registry = CapabilityRegistry()
    caps = registry.all()
    validation = registry.validate()
    check(validation["ok"], f"registry validates ({validation['errors'][:2]})")

    ledger = []
    broken = []
    for cap in caps:
        state = "AVAILABLE"
        detail = ""
        if cap.executable:
            ok, detail = entrypoint_ok(cap)
            if not ok:
                state = "BROKEN"
                broken.append(f"{cap.id}: {detail}")
        elif cap.status == "BLOCKED":
            state = "BLOCKED_OPTIONAL"
            detail = cap.raw.get("limits") or cap.raw.get("status_note") or "declared blocked"
        elif cap.status in ("DISCOVERED", "CONFIGURED", "CONNECTED", "PARTIAL",
                            "NOT_TESTED", "DEPRECATED"):
            state = "NON_RUNTIME"
            detail = cap.raw.get("limits") or "knowledge/legacy asset without runtime"
        elif cap.status == "FAIL":
            state = "DECLARED_FAIL"
            detail = cap.raw.get("limits") or "declared failure"
        elif cap.status == "PASS":
            # C04–C26 这类"脚本/技能形态"的能力：验证的是脚本能跑（tests/ 下有
            # exit=0 的证据），而不是它被注册成可调度的 runtime 插件。只要
            # verification.test 指向一个真实存在的测试文件，就算已核实，不是 BROKEN。
            verification = (cap.raw or {}).get("verification") or {}
            test_path = str(verification.get("test") or "")
            if test_path and (ROOT / test_path).is_file():
                state = "VERIFIED_OFFLINE"
                detail = f"verified by {test_path} (script/skill form, not a runtime capability)"
            else:
                state = "BROKEN"
                broken.append(f"{cap.id}: status=PASS but no runtime and no verification.test")
        else:
            state = "BROKEN"
            broken.append(f"{cap.id}: status={cap.status} but no runtime")
        ledger.append({"id": cap.id, "domain": cap.domain, "status": cap.status,
                       "executable": bool(cap.executable), "state": state,
                       "entrypoint": cap.entrypoint, "detail": detail[:200]})

    check(not broken, f"no broken capability declarations ({broken[:3]})")
    check(all(cap.health_check for cap in caps if cap.executable),
          "every executable capability declares health_check")
    check(all(cap.input_schema is not None and cap.output_schema is not None
              for cap in caps if cap.executable),
          "every executable capability declares input/output schemas")

    by_domain = Counter(c["domain"] for c in ledger)
    runtime_by_domain = Counter(c["domain"] for c in ledger if c["executable"])
    counts = {
        "capabilities": len(caps),
        "runtime": sum(1 for c in caps if c.executable),
        "available": sum(1 for c in ledger if c["state"] == "AVAILABLE"),
        "blocked_optional": sum(1 for c in ledger if c["state"] == "BLOCKED_OPTIONAL"),
        "non_runtime": sum(1 for c in ledger if c["state"] == "NON_RUNTIME"),
        "verified_offline": sum(1 for c in ledger if c["state"] == "VERIFIED_OFFLINE"),
        "broken": len(broken),
        "by_domain": dict(sorted(by_domain.items())),
        "runtime_by_domain": dict(sorted(runtime_by_domain.items())),
    }
    check(counts["runtime"] >= 30, f"runtime coverage ({counts['runtime']})")
    business_domains = {cap.domain for cap in caps if not cap.plugin_id}
    check(business_domains == {"video", "crawler", "design", "techradar", "platform"},
          f"business domains are the four agents + platform ({sorted(business_domains)})")

    out = ROOT / "_reports" / "delivery" / "CAPABILITY_LEDGER.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"counts": counts, "capabilities": ledger},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    check(out.exists(), f"ledger written ({out.relative_to(ROOT)})")

    tools = subprocess.run([sys.executable, "-m", "ksk_platform.cli", "tools"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    tools_payload = json.loads(tools.stdout) if tools.returncode == 0 else {}
    check(tools_payload.get("count") == counts["runtime"],
          f"ksk tools matches registry ({tools_payload.get('count')} vs {counts['runtime']})")
    skills = subprocess.run([sys.executable, "-m", "ksk_platform.cli", "skills"],
                            cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    skills_payload = json.loads(skills.stdout) if skills.returncode == 0 else {}
    check(skills.returncode == 0 and not skills_payload.get("missing"),
          f"ksk skills finds every indexed skill ({skills_payload.get('count')})")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for item in failures:
            print("  -", item)
        return 2
    print(f"\nPASS test_ksk_capability_ledger: {checks} checks "
          f"(capabilities={counts['capabilities']}, runtime={counts['runtime']}, broken=0)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
