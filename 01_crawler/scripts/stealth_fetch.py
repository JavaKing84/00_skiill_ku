#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stealth_fetch.py — 三层栈命令行入口（引擎 / 挑战识别 / 打码）。

用法示例（Linux/macOS 与 Windows 通用，路径用引号包住）：

    # 0. 先看本机有什么内核、什么打码后端
    python 01_crawler/scripts/stealth_fetch.py --status

    # 1. 直接采一页（auto：可用内核里挑最强的，遇到挑战才升级）
    python 01_crawler/scripts/stealth_fetch.py --url "https://example.com/post" --json out.json

    # 2. Turnstile 站：本地点击 → 失败再打码 API
    python 01_crawler/scripts/stealth_fetch.py --url "https://example.com" --solver click

    # 3. 一定要过：指定引擎与 provider，并复用登录 profile
    TWOCAPTCHA_API_KEY=xxx python 01_crawler/scripts/stealth_fetch.py \
      --url "https://example.com" --engine cloakbrowser --solver twocaptcha \
      --profile "$HOME/.ksk/profiles/shop" --headed

    # 4. 人工接管：弹出真浏览器，你点完它自己继续
    CRAWLER_HEADED=1 python 01_crawler/scripts/stealth_fetch.py --url "https://example.com" --solver human --headed

退出码：0 OK / 3 BLOCKED（缺 key、被拦、人工超时）/ 2 FAILED / 1 参数错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="stealth_fetch.py",
        description="反检测采集：引擎降级链 + 人机验证识别 + 官方打码/点击/人工接管。")
    ap.add_argument("--url", default="", help="目标 URL（与 --file 二选一）")
    ap.add_argument("--file", default="", help="本地 HTML 文件（离线复现用）")
    ap.add_argument("--engine", default=os.environ.get("KSK_STEALTH_ENGINE", "auto"),
                    help="auto / cloakbrowser / patchright / camoufox / playwright")
    ap.add_argument("--solver", default=os.environ.get("KSK_STEALTH_SOLVER", "auto"),
                    help="auto / click / human / twocaptcha / capsolver / nopecha")
    ap.add_argument("--headed", action="store_true", help="显示浏览器窗口（Turnstile 点击与人工接管必需）")
    ap.add_argument("--profile", default="", help="持久化 user-data-dir（复用登录态）")
    ap.add_argument("--proxy", default=os.environ.get("SKILLKIT_PROXY", ""), help="http://host:port")
    ap.add_argument("--locale", default="zh-CN", help="浏览器语言")
    ap.add_argument("--timeout-ms", type=int, default=45000, help="单次导航超时")
    ap.add_argument("--max-rounds", type=int, default=3, help="挑战处理最大轮数")
    ap.add_argument("--challenge-wait", type=float, default=20.0,
                    help="托管挑战等待秒数（真内核自己跑 JS 的时间）")
    ap.add_argument("--human-timeout", type=float, default=180.0, help="人工接管最长等待秒数")
    ap.add_argument("--solve-timeout", type=float, default=180.0, help="打码 API 等待秒数")
    ap.add_argument("--no-extract", action="store_true", help="只落 HTML/截图，不抽正文")
    ap.add_argument("--extract-engine", default="auto",
                    choices=["auto", "trafilatura", "readability", "builtin"])
    ap.add_argument("--out", default="", help="输出目录（默认 .ksk/workspaces/stealth）")
    ap.add_argument("--json", default="", help="把完整报告写到这个 JSON 路径")
    ap.add_argument("--ledger", default="", help="覆盖账本路径（默认 .ksk/stealth/attempts.jsonl）")
    ap.add_argument("--status", action="store_true", help="只打印内核/求解器可用性，不采集")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from ksk_platform.stealth.runner import stealth_fetch, stealth_status_cap

    if args.status:
        report = stealth_status_cap({"engine": args.engine})
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    if not args.url and not args.file:
        print("需要 --url 或 --file（或用 --status 自检）", file=sys.stderr)
        return 1

    report = stealth_fetch(
        args.url, file=args.file, engine=args.engine, solver=args.solver,
        headless=not args.headed, profile=args.profile or None,
        proxy=args.proxy or None, locale=args.locale, timeout_ms=args.timeout_ms,
        max_rounds=args.max_rounds, challenge_wait_s=args.challenge_wait,
        human_timeout_s=args.human_timeout, solve_timeout_s=args.solve_timeout,
        extract=not args.no_extract, extract_engine=args.extract_engine,
        out_dir=args.out or None, ledger=args.ledger or None,
    )
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    summary = {key: report[key] for key in
               ("url", "status", "engine", "http_status", "rounds", "challenge_kinds",
                "solver_used", "cost_usd", "chars", "elapsed_ms", "blocked_reason",
                "screenshot", "text_path", "ledger_path") if key in report}
    if "challenge_kinds" not in summary:
        summary["challenge_kinds"] = [c.get("kind") for c in report.get("challenges") or []]
    summary["unblock"] = report.get("unblock")
    summary["notes"] = (report.get("notes") or [])[-4:]
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if report["status"] == "OK":
        return 0
    if report["status"] in ("BLOCKED", "EMPTY"):
        return 3
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
