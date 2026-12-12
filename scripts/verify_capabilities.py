#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_capabilities.py — 把注册表里"历史遗留"的 C 条目在本机重新跑一遍并记账。

背景：C01–C26 是 Windows 时代的能力清单，迁到 Linux 后统一标成
``legacy PASS came from the Windows host; not re-verified`` —— 于是
``ksk capabilities`` 里有 25 条「未通过」，却分不清哪些是真的坏了、
哪些只是没重跑、哪些在等外部凭据。

本脚本按每条目的 ``acceptance_tests`` / ``verify_steps`` 里的测试文件逐个执行：
- exit=0  → 记为 verified，状态改 PASS，写入 verification{test,evidence,host,verified_at}
- exit=3  → BLOCKED（缺凭据/客户端，不算代码失败），写入 unblock 说明
- 其他    → FAILED，保留原状态并记录 stderr 尾部

用法：
  .venv/bin/python scripts/verify_capabilities.py            # 跑并输出报告
  .venv/bin/python scripts/verify_capabilities.py --write    # 同时回写 registry
  .venv/bin/python scripts/verify_capabilities.py --only C15,C16
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "CAPABILITY_REGISTRY.yaml"
PY = sys.executable
HOST = f"{platform.system()} {platform.release()} / Python {platform.python_version()}"

# 有些条目没有 acceptance_tests，但 verify_steps 里点了测试文件。
TEST_RE = re.compile(r"(tests/[\w./-]+\.py)")


def tests_for(cap: dict) -> list[Path]:
    found: list[Path] = []
    for text in list(cap.get("acceptance_tests") or []) + list(cap.get("verify_steps") or []):
        for rel in TEST_RE.findall(str(text)):
            path = ROOT / rel
            if path.is_file() and path not in found:
                found.append(path)
    return found


_CACHE: dict[str, tuple[int, str, float]] = {}


def run_test(path: Path, timeout: float = 900) -> tuple[int, str, float]:
    key = str(path)
    if key in _CACHE:
        return _CACHE[key]
    started = time.time()
    try:
        proc = subprocess.run([PY, str(path)], cwd=ROOT, capture_output=True,
                              text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s", time.time() - started
    out = (proc.stdout or "") + (proc.stderr or "")
    tail = "\n".join([line for line in out.strip().splitlines() if line.strip()][-3:])
    result = (proc.returncode, tail[:400], time.time() - started)
    _CACHE[key] = result
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="回写 CAPABILITY_REGISTRY.yaml")
    ap.add_argument("--only", default="", help="只处理这些 id，逗号分隔")
    ap.add_argument("--json", default="", help="把报告写成 JSON 到此路径")
    args = ap.parse_args()

    import yaml

    data = yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))
    only = {s.strip() for s in args.only.split(",") if s.strip()}

    results = []
    for cap in data["capabilities"]:
        cid = str(cap.get("id"))
        if cap.get("status") == "PASS":
            continue
        if only and cid not in only:
            continue
        tests = tests_for(cap)
        if not tests:
            results.append({"id": cid, "status": cap.get("status"), "action": "no-test",
                            "detail": "该条目没有可执行的验收测试文件"})
            continue
        worst = 0
        details = []
        for path in tests:
            code, tail, secs = run_test(path)
            details.append({"test": path.name, "exit": code, "tail": tail, "secs": round(secs, 1)})
            if code != 0:
                worst = code
                break
        results.append({"id": cid, "status": cap.get("status"), "action": "ran",
                        "exit": worst, "tests": details,
                        "verdict": "PASS" if worst == 0 else ("BLOCKED" if worst == 3 else "FAILED")})

    # 汇总
    summary = {"host": HOST, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": results}
    passed = [r for r in results if r.get("verdict") == "PASS"]
    blocked = [r for r in results if r.get("verdict") == "BLOCKED"]
    failed = [r for r in results if r.get("verdict") == "FAILED"]
    notest = [r for r in results if r.get("action") == "no-test"]
    summary["counts"] = {"PASS": len(passed), "BLOCKED": len(blocked),
                         "FAILED": len(failed), "no-test": len(notest)}

    for r in results:
        mark = r.get("verdict") or r.get("action")
        extra = ""
        if r.get("tests"):
            extra = f" ({r['tests'][0]['test']}, exit={r['tests'][0]['exit']})"
        print(f"{mark:9} {r['id']:6}{extra}")

    print(f"\n汇总：PASS={len(passed)} BLOCKED={len(blocked)} FAILED={len(failed)} 无测试={len(notest)}")

    if args.json:
        Path(args.json).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告：{args.json}")

    if args.write:
        text = REGISTRY.read_text(encoding="utf-8")
        changed = 0
        for r in results:
            if r.get("action") != "ran" or r.get("verdict") != "PASS":
                continue
            cid = r["id"]
            # 定位该条目块：从 `- id: <cid>` 到下一个顶层 `- id:`
            pattern = re.compile(rf"(?m)^- id: {re.escape(cid)}\n")
            m = pattern.search(text)
            if not m:
                continue
            start = m.start()
            nxt = re.search(r"(?m)^- id: ", text[m.end():])
            end = m.end() + nxt.start() if nxt else len(text)
            block = text[start:end]
            evidence = f"{r['tests'][0]['test']} exit=0 on this host"
            replacement = block
            replacement = re.sub(r"(?m)^  status: \S+$", "  status: PASS", replacement, count=1)
            replacement = re.sub(
                r"(?m)^  verification:\n(?:    [^\n]*\n)*", 
                ("  verification:\n"
                 f"    test: tests/{r['tests'][0]['test']}\n"
                 f"    evidence: {evidence}\n"
                 f"    verified_at: '{time.strftime('%Y-%m-%d')}'\n"
                 f"    host: {HOST}\n"),
                replacement, count=1)
            replacement = re.sub(
                r"(?m)^  status_note: [^\n]*$", "  status_note: verified by the cited test on this host",
                replacement, count=1)
            if replacement != block:
                text = text[:start] + replacement + text[end:]
                changed += 1
        REGISTRY.write_text(text, encoding="utf-8")
        print(f"registry 已回写：{changed} 条转为 PASS")

    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
