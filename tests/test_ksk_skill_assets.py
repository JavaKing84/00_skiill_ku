#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Legacy / core skill asset integrity.

Fails when a recovered asset is silently dropped, the ignore rules hide it, the
registry advertises an unexecutable capability, or an excluded job-search skill
sneaks back into the default registry.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.design import verify_bundle  # noqa: E402
from ksk_platform.registry import CapabilityRegistry  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def main() -> int:
    # 03_design: canonical skill present, complete and not ignored
    skill = ROOT / "03_design" / "huashu-design" / "SKILL.md"
    check(skill.exists(), "03_design/huashu-design/SKILL.md exists")
    if skill.exists():
        text = skill.read_text(encoding="utf-8", errors="replace")
        check('version: "3.4.2"' in text[:600], "SKILL.md keeps upstream version 3.4.2")
        check(len(text) > 8_000, f"SKILL.md is the original-sized file ({len(text)} chars)")
    check((ROOT / "03_design" / "huashu-design" / "LICENSE").exists(),
          "upstream MIT LICENSE is vendored")
    bundle = verify_bundle()
    check(bundle["ok"] and bundle["files"] >= 270,
          f"bundle hashes verify ({bundle['files']} files)")

    ignored = subprocess.run(["git", "check-ignore", "-q",
                              "03_design/huashu-design/SKILL.md"], cwd=ROOT)
    check(ignored.returncode != 0, "03_design is NOT hidden by .gitignore")

    # 04_techradar: files present; DB absence is an explicit external blocker
    for rel in ("04_techradar/SKILL.md", "04_techradar/scripts/radar_query.py",
                "04_techradar/scripts/collect_github_issues.py",
                "04_techradar/scripts/collect_reddit_topics.py"):
        check((ROOT / rel).exists(), f"{rel} exists")
    db = ROOT / "04_techradar" / "data" / "techradar.db"
    if db.exists():
        import sqlite3
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            entries = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        finally:
            conn.close()
        check(integrity == "ok", f"techradar.db is a real valid database (entries={entries})")
    else:
        check(True, "techradar.db absent (BLOCKED_DATA until local init)")

    # 目录标准：四个 Agent 连续编号，旧目录退出工作区
    for name in ("01_crawler", "02_video", "03_design", "04_techradar"):
        check((ROOT / name).is_dir(), f"{name} is a top-level agent directory")
    for legacy in ("03_video", "04_design", "06_techradar", "02_jobsearch",
                   "07_bossauto", "_interview_prep", "00_library_architect", "_backup"):
        check(not (ROOT / legacy).exists(), f"legacy directory {legacy} is removed")

    # 05_school: genuinely missing; must be documented, never invented
    check(not (ROOT / "05_school").exists(), "05_school is absent (no fabricated skill)")
    status_file = ROOT / "_reports" / "delivery" / "SKILL_ASSET_STATUS.json"
    if status_file.exists():
        status = json.loads(status_file.read_text(encoding="utf-8"))
        entry = {e.get("name"): e for e in status.get("assets", [])}
        check(entry.get("school", {}).get("status") == "MISSING",
              "05_school is recorded as MISSING in SKILL_ASSET_STATUS.json")
        check(entry.get("huashu-design", {}).get("status") in ("PRESENT", "MOVED"),
              "03_design is recorded as PRESENT/MOVED")
        check(entry.get("huashu-design", {}).get("files", 0) >= 270,
              "03_design file count is recorded")
        check(entry.get("video", {}).get("original_path") == "03_video"
              and entry.get("video", {}).get("current_path", "").startswith("02_video"),
              "video migration 03_video -> 02_video is recorded")
        check(entry.get("techradar", {}).get("current_path") == "04_techradar",
              "techradar migration 06_techradar -> 04_techradar is recorded")
        check(entry.get("jobsearch", {}).get("status") == "REMOVED",
              "jobsearch is recorded as REMOVED")
    else:
        check(False, "_reports/delivery/SKILL_ASSET_STATUS.json exists")

    # registry: design real, job-search removed
    registry = CapabilityRegistry()
    for cap_id in ("design.huashu_status", "design.huashu_render_check"):
        cap = registry.get(cap_id)
        check(cap is not None and cap.executable and cap.status == "PASS",
              f"{cap_id} is registered and executable")
    ids = {c.id for c in registry.all()}
    for forbidden in ("C21", "C27", "design.produce", "jobsearch", "boss"):
        check(not any(forbidden in cid for cid in ids),
              f"no default capability references {forbidden}")
    check(not any(c.domain in ("boss", "jobsearch") for c in registry.all()),
          "no boss/jobsearch domain remains in the default registry")
    check(any(c.domain == "techradar" for c in registry.all()),
          "techradar capability entries are still declared (status honest)")
    # 允许"脚本/技能形态"的 PASS：它们不注册成可调度 runtime，但必须有 verification.test
    # 指向真实存在的测试（与 CAPABILITY_LEDGER 的 VERIFIED_OFFLINE 同一口径）。
    def _verified_offline(cap) -> bool:
        ver = (cap.raw or {}).get("verification") or {}
        test = str(ver.get("test") or "")
        return bool(test) and (ROOT / test).is_file()

    check(not any(c.domain == "techradar" and c.status == "PASS"
                  and not c.executable and not _verified_offline(c)
                  for c in registry.all()),
          "no techradar entry claims PASS without runtime or verification.test")
    validation = registry.validate()
    check(validation["ok"], f"registry validates ({validation['errors'][:2]})")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_skill_assets: {checks} checks "
          "(01-04 agents/03 design present/05 missing/04 techradar partial/job removed/registry consistent)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
