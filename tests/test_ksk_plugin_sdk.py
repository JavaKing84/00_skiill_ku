#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plugin SDK tests: discovery, schema validation, dependency errors, duplicate
protection, disable switch, and execution of a third-party capability through
the real DAG + executor (no core code modified for the plugin).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.dag import WorkflowRunner  # noqa: E402
from ksk_platform.executor import CapabilityExecutor  # noqa: E402
from ksk_platform.plugins import load_plugins, sdk_health  # noqa: E402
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


def write_plugin(base: Path, folder: str, manifest: dict) -> None:
    d = base / folder
    d.mkdir(parents=True, exist_ok=True)
    import yaml
    (d / "plugin.yaml").write_text(yaml.safe_dump(manifest, allow_unicode=True),
                                   encoding="utf-8")


def manifest(pid: str, caps: list[dict], **extra) -> dict:
    plugin = {"id": pid, "name": pid, "version": "0.1.0", "capabilities": caps,
              "permissions": [], "requires": []}
    plugin.update(extra)
    return {"api_version": "1", "plugin": plugin}


CAP = {"id": "demo.dup", "name": "dup",
       "entrypoint": "python:ksk_plugins.demo_text_stats.plugin:word_count"}


def main() -> int:
    # 1) default plugin is discovered and executable ---------------------------
    registry = CapabilityRegistry()
    cap = registry.get("demo.word_count")
    check(cap is not None and cap.executable, "demo.word_count discovered and executable")
    check(cap.plugin_id == "demo.text_stats" and cap.plugin_version == "0.1.0",
          "plugin metadata is attached to the capability")
    validation = registry.validate()
    check(validation["ok"], f"registry stays valid with a plugin ({validation['errors']})")
    check(validation["plugins"]["count"] >= 1 and validation["plugins"]["ok"],
          f"plugin section reports health: {validation['plugins']}")

    # 2) run the third-party capability through the DAG ------------------------
    with tempfile.TemporaryDirectory() as td:
        store = TaskStore(Path(td) / "db.sqlite")
        plan = {
            "workflow_type": "plugin",
            "inputs": {"text": "这是一个 plugin SDK 测试 with 7 words."},
            "tasks": [{
                "task_id": "demo", "capability_id": "demo.word_count",
                "name": "text stats", "depends_on": [],
                "input": {"text": {"$input": "text"}},
                "timeout": 30, "max_retries": 0, "fallback": [],
                "optional": False, "approval_required": False,
            }],
        }
        wid = store.create_workflow("plugin demo", plan,
                                    {"inputs": plan["inputs"], "budget_usd": 0.1})
        runner = WorkflowRunner(store, registry, CapabilityExecutor(registry),
                                Path(td) / "ws")
        status = runner.run(wid, max_workers=1)
        task = store.get_task("demo")
        out = (task or {}).get("output") or {}
        check(status == "SUCCEEDED", f"plugin capability runs through the DAG ({status})")
        check(out.get("chars", 0) > 0 and out.get("cjk_chars", 0) > 0,
              f"plugin output is real: {out}")
        check((Path(td) / "ws" / wid / "plugin_text_stats" / "stats.json").exists(),
              "plugin wrote its artifact into the workflow workspace")

    # 3) incompatible api_version is rejected ---------------------------------
    with tempfile.TemporaryDirectory() as td:
        bad = manifest("bad.api", [{**CAP, "id": "bad.cap"}])
        bad["api_version"] = "99"
        write_plugin(Path(td), "bad_api", bad)
        os.environ["KSK_PLUGIN_DIR"] = td
        report = load_plugins()
        check(any("api_version" in e for e in report["errors"]),
              f"incompatible api_version reported: {report['errors']}")
        check(not any(c["id"] == "bad.cap" for c in report["capabilities"]),
              "incompatible plugin capability is not loaded")

    # 4) missing dependency is explicit ---------------------------------------
    with tempfile.TemporaryDirectory() as td:
        dep = manifest("dep.plugin", [{**CAP, "id": "dep.cap"}],
                       requires=["definitely_missing_module_xyz"])
        write_plugin(Path(td), "dep", dep)
        os.environ["KSK_PLUGIN_DIR"] = td
        report = load_plugins()
        plugin = report["plugins"][0]
        check(plugin["status"] == "BLOCKED" and "missing required modules" in plugin["detail"],
              f"missing dependency is BLOCKED: {plugin['detail']}")
        check(not any(c["id"] == "dep.cap" for c in report["capabilities"]),
              "blocked plugin contributes no capability")

    # 5) disabled plugin is skipped without error ------------------------------
    with tempfile.TemporaryDirectory() as td:
        off = manifest("off.plugin", [{**CAP, "id": "off.cap"}], enabled=False)
        write_plugin(Path(td), "off", off)
        os.environ["KSK_PLUGIN_DIR"] = td
        report = load_plugins()
        check(report["plugins"][0]["status"] == "DISABLED" and not report["errors"],
              "disabled plugin is skipped silently")

    # 6) a plugin may not shadow a core capability -----------------------------
    with tempfile.TemporaryDirectory() as td:
        shadow = manifest("shadow.plugin", [{**CAP, "id": "video.rough_cut"}])
        write_plugin(Path(td), "shadow", shadow)
        os.environ["KSK_PLUGIN_DIR"] = td
        shadow_registry = CapabilityRegistry()
        errs = shadow_registry.validate()["errors"]
        check(any("duplicate capability id from plugin" in e for e in errs),
              f"core capability cannot be shadowed: {errs}")
        core = shadow_registry.get("video.rough_cut")
        check(core is not None and core.plugin_id == "",
              "core capability object is untouched")

    # 7) health surface --------------------------------------------------------
    os.environ.pop("KSK_PLUGIN_DIR", None)
    health = sdk_health()
    check(health["ok"] and "demo.word_count" in health["capabilities"],
          f"SDK health lists the demo capability: {health['capabilities']}")
    check("in-process" in health["isolation"], "isolation limits are stated honestly")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_plugin_sdk: {checks} checks (discovery/validation/deps/"
          "disable/shadow/DAG execution)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
