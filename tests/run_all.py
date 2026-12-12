#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_all.py — 统一测试运行器（旧 13 套 + 2.0 平台/视频测试）。

- 逐套运行 tests/ 下的测试，日志落 `_logs/test_run_<ts>/`；
- 退出码 0 = PASS，3 = BLOCKED（缺本地真实数据/未安装客户端，不算代码失败），
  其他非 0 = FAIL；
- 子进程注入 `.ksk/bin` 的 ffmpeg/ffprobe（跨平台，不依赖系统 PATH）；
- 生成 `_reports/TEST_REPORT_<ts>.md` 与 `.json`。

用法：
  python tests/run_all.py            # 全量
  python tests/run_all.py --only test_techradar.py,test_lifecycle.py
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
LOG_DIR = ROOT / "_logs"
REPORT_DIR = ROOT / "_reports"
sys.path.insert(0, str(ROOT))

SUITES = [
    "skill_sync_check.py",
    "test_skillkit_contract.py",
    "test_techradar.py",
    "test_registry.py",
    "test_lifecycle.py",
    "test_triggers.py",
    "test_crawl_tools.py",
    "test_video_pipeline.py",
    "test_remediation.py",
    "test_quality_review.py",
    "test_dual_channel.py",
    "test_scenarios.py",
    "test_zcl_integration.py",
    # 00_skiill_ku 2.0 platform + video director
    "test_ksk_state.py",
    "test_ksk_dag.py",
    "test_ksk_registry.py",
    "test_ksk_intent.py",
    "test_ksk_router.py",
    "test_ksk_plugin_manager.py",
    "test_ksk_video_director.py",
    "test_ksk_licensing.py",
    "test_ksk_license_degrade.py",
    "test_ksk_college_models.py",
    "test_ksk_plugin_sdk.py",
    "test_ksk_webui.py",
    "test_ksk_partial.py",
    "test_ksk_agent_tools.py",
    "test_ksk_agent_runtime.py",
    "test_ksk_agent_control.py",
    "test_ksk_sandbox.py",
    "test_ksk_video_semantics.py",
    "test_ksk_subtitles.py",
    "test_ksk_console.py",
    "test_ksk_design.py",
    "test_ksk_skill_assets.py",
    "test_ksk_agents.py",
    "test_ksk_cross_agent.py",
    "test_ksk_collectors.py",
    "test_ksk_browser.py",
    "test_ksk_techradar_db.py",
    "test_ksk_research_video.py",
    "test_ksk_capability_ledger.py",
    "test_ksk_video_60s.py",
    "test_ksk_mcp.py",
    "test_ksk_mcp_video.py",
    "test_ksk_video_e2e.py",
]
# 允许带 PENDING 标记通过的套件（P0-1 暂缓项）
PENDING_ALLOWED = {"skill_sync_check.py", "test_remediation.py"}
BLOCKED_EXIT = 3


def child_env() -> dict[str, str]:
    env = dict(os.environ)
    try:
        from ksk_platform.config import tool_env
        resolved = tool_env()
        if resolved.get("PATH"):
            env["PATH"] = resolved["PATH"]
        for key in ("KSK_FFMPEG", "KSK_FFPROBE"):
            if resolved.get(key):
                env[key] = resolved[key]
    except Exception:
        pass
    return env


def run_one(name: str, log_dir: Path, env: dict[str, str], timeout: int = 900) -> dict:
    path = TESTS / name
    t0 = time.time()
    proc = subprocess.run([sys.executable, str(path)], capture_output=True, text=True,
                          cwd=str(ROOT), timeout=timeout, env=env)
    out = (proc.stdout or "") + (proc.stderr or "")
    (log_dir / f"{name}.log").write_text(out, encoding="utf-8")
    pending = proc.returncode == 0 and "PENDING" in out and name in PENDING_ALLOWED
    if proc.returncode == 0:
        status = "PENDING" if pending else "PASS"
    elif proc.returncode == BLOCKED_EXIT:
        status = "BLOCKED"
    else:
        status = "FAIL"
    return {
        "suite": name,
        "status": status,
        "exit": proc.returncode,
        "seconds": round(time.time() - t0, 1),
        "tail": out.strip().splitlines()[-12:],
    }


# 已知的长测试：全流程视频渲染 / 多次 DAG 回放，单独给预算
LONG_RUNNING = {
    "test_ksk_license_degrade.py": 1500,
    "test_ksk_video_e2e.py": 900,
    "test_ksk_video_60s.py": 1200,
    "test_ksk_mcp_video.py": 600,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="逗号分隔的测试文件名")
    ap.add_argument("--timeout", type=int, default=900,
                    help="单个测试的墙钟上限（秒），默认 900；卡死时按 FAIL 记账而不是拖住整轮")
    args = ap.parse_args()
    suites = [s.strip() for s in args.only.split(",") if s.strip()] or SUITES

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_dir = LOG_DIR / f"test_run_{ts}"
    log_dir.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    env = child_env()

    results = []
    for name in suites:
        print(f"\n===== {name} =====", flush=True)
        # 少数套件本身要十几分钟（全流程视频渲染），给它们单独的墙钟预算；
        # 其余用统一默认值，卡死就按 FAIL 记账而不是拖住整轮。
        budget = LONG_RUNNING.get(name, args.timeout)
        try:
            r = run_one(name, log_dir, env, timeout=budget)
        except subprocess.TimeoutExpired:
            r = {"suite": name, "status": "FAIL", "exit": "TIMEOUT", "seconds": budget,
                 "tail": [f"TIMEOUT > {budget}s"]}
        results.append(r)
        print(f"{r['status']} {name} exit={r['exit']} {r['seconds']}s", flush=True)
        for line in r["tail"]:
            print("  " + line, flush=True)

    counts = {k: sum(1 for r in results if r["status"] == k)
              for k in ("PASS", "PENDING", "BLOCKED", "FAIL")}
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "log_dir": str(log_dir),
        "counts": counts,
        "results": results,
    }
    (REPORT_DIR / f"TEST_REPORT_{ts}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# 全量测试报告 {ts}",
        "",
        f"- 运行器：`tests/run_all.py`",
        f"- 日志：`{log_dir}`",
        f"- 结果：PASS {counts['PASS']} / PENDING {counts['PENDING']} / "
        f"BLOCKED {counts['BLOCKED']} / FAIL {counts['FAIL']}",
        "",
        "| 套件 | 状态 | 退出码 | 耗时(s) |",
        "|---|---|---:|---:|",
    ]
    for r in results:
        lines.append(f"| `{r['suite']}` | {r['status']} | {r['exit']} | {r['seconds']} |")
    lines += [
        "",
        "> PASS = 真实执行且断言通过；PENDING = 已知暂缓项；"
        "BLOCKED = 缺本地真实数据/未安装客户端，未执行断言，不冒充 PASS；FAIL = 代码或断言失败。",
        "",
    ]
    (REPORT_DIR / f"TEST_REPORT_{ts}.md").write_text("\n".join(lines), encoding="utf-8")

    print(f"\nSUMMARY: PASS={counts['PASS']} PENDING={counts['PENDING']} "
          f"BLOCKED={counts['BLOCKED']} FAIL={counts['FAIL']}")
    print(f"REPORT: {REPORT_DIR / f'TEST_REPORT_{ts}.md'}")
    return 0 if counts["FAIL"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
