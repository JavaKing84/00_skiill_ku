#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bind_legacy_capabilities.py — 把 C04–C26 从"历史口头证据"接到可执行测试上。

C01–C26 是 Windows 时代写下的能力清单，``verify_steps`` 里是「2026-11-21 实测
计划 5.5s 实得 5.52s」这类散文，不能重跑，因此在 Linux 上一直挂在 NOT_TESTED。

本脚本做两件事，都是幂等的：

1. **绑定**：给本条目的 ``acceptance_tests`` 写上真正能跑的测试文件；
2. **标注阻断**：对确实缺外部条件的条目（凭据 / 依赖 / 平台 / 第三方插件）
   写 ``unblock``，说明需要什么、怎么解锁、以及"在没这个条件时正确行为是什么"。

它只改文本，不判断通过与否——通过与否交给 ``scripts/verify_capabilities.py``
真跑测试后回写。

用法：
  .venv/bin/python scripts/bind_legacy_capabilities.py          # 写回 registry
  .venv/bin/python scripts/bind_legacy_capabilities.py --check  # 只报告差异
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "CAPABILITY_REGISTRY.yaml"

# 条目 -> 真正覆盖它的测试文件
BINDINGS: dict[str, str] = {
    "C04": "tests/test_ksk_legacy_video.py",
    "C05": "tests/test_ksk_legacy_video.py",
    "C06": "tests/test_ksk_legacy_video.py",
    "C22": "tests/test_ksk_legacy_video.py",
    "C25": "tests/test_ksk_legacy_video.py",
    "C20": "tests/test_ksk_legacy_intel.py",
    "C23": "tests/test_ksk_legacy_intel.py",
    "C24": "tests/test_ksk_legacy_intel.py",
    "C09": "tests/test_quality_review.py",
    "C19": "tests/test_quality_review.py",
    "C26": "tests/test_remediation.py",
}

# 条目 -> 阻断说明
UNBLOCK: dict[str, dict] = {
    "C01": {
        "kind": "dependency",
        "needs": ["playwright"],
        "steps": [
            ".venv/bin/pip install playwright && .venv/bin/playwright install chromium",
            'python -c "import playwright; print(playwright.__version__)"',
            ".venv/bin/python scripts/verify_capabilities.py --only C01 --write",
        ],
        "verified_without": "crawler.extract_any 的 SSR 分支与验证码 NEEDS_HUMAN 判定在无浏览器时已实测通过；SPA 分支明确报 NEEDS_BROWSER，不静默返回空正文",
    },
    "C07": {
        "kind": "credential",
        "needs": ["FOLO_SESSION_TOKEN"],
        "steps": [
            "登录 https://app.folo.is → DevTools → Application → Cookies 复制 __Secure-better-auth.session_token",
            "写入仓库根 .env：FOLO_SESSION_TOKEN=...（.env 已被 .gitignore 排除，不提交）",
            ".venv/bin/python 04_techradar/scripts/collect_folo.py --limit 5",
        ],
        "verified_without": "test_quality_review R9 断言无效凭据被拒（exit=2）、无凭据时 BLOCKED，且认证通道阻塞不影响公开通道",
    },
    "C08": {
        "kind": "credential",
        "needs": ["REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_REFRESH_TOKEN"],
        "steps": [
            "在 https://developers.reddit.com/app-registration 注册 script 类型应用",
            "走 OAuth 拿 refresh_token（只写 .env，不写进任何受版本控制的文件）",
            ".venv/bin/python 04_techradar/scripts/collect_reddit.py --subreddit LocalLLaMA --limit 5",
        ],
        "verified_without": "test_quality_review R9 断言无凭据/无审批时 BLOCKED（exit=3）、无效凭据被拒，且不影响公开通道",
    },
    "C10": {
        "kind": "platform",
        "needs": ["youdao-note MCP（Windows exe）"],
        "steps": [
            "在 Windows 主机安装有道云笔记客户端并以 stdio 暴露 MCP",
            "或改接任意支持 Markdown 的笔记后端（dsh / Trae 侧）",
        ],
        "verified_without": "本机为 Linux，没有可执行入口；该能力未接线，不会被误报为可用",
    },
    "C11": {
        "kind": "external-plugin",
        "needs": ["Trae lark 插件（22 skills）"],
        "steps": [
            "在 Trae CN 中安装 lark 插件并授予应用权限",
            "本仓库只在 adapters/ 记录接入形态，不复制第三方插件实现",
        ],
        "verified_without": "未安装时能力保持 DISCOVERED，不参与 Planner 调度",
    },
    "C12": {
        "kind": "external-plugin",
        "needs": ["Trae office-plugin 或 python-docx/python-pptx"],
        "steps": [
            "装 Trae office 插件，或按需 pip install python-docx python-pptx（本仓库的可选依赖约定要求逐次批准）",
        ],
        "verified_without": "02_video 与 03_design 的 HTML/Markdown 产出不依赖该插件，缺失时不影响主流程",
    },
}


def block_span(text: str, cid: str) -> tuple[int, int] | None:
    m = re.search(rf"(?m)^- id: {re.escape(cid)}\n", text)
    if not m:
        return None
    nxt = re.search(r"(?m)^- id: ", text[m.end():])
    end = m.end() + nxt.start() if nxt else len(text)
    return m.start(), end


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只报告差异，不写文件")
    args = ap.parse_args()

    text = REGISTRY.read_text(encoding="utf-8")
    report: list[str] = []

    for cid, test in BINDINGS.items():
        span = block_span(text, cid)
        if not span:
            report.append(f"MISS  {cid}: 条目不存在")
            continue
        a, b = span
        blk = text[a:b]
        # 原文件里 acceptance_tests 有两种形态：块列表，或 `*anchor` 单行引用。
        # 先全部删掉（包括重复键），再在 status 前写一份干净的。
        stripped = re.sub(r"(?m)^  acceptance_tests:(?: [^\n]*)?\n(?:  - [^\n]*\n)*", "", blk)
        new_blk = re.sub(r"(?m)^  status: ",
                         f"  acceptance_tests:\n  - {test}\n  status: ", stripped, count=1)
        if new_blk == blk:
            continue
        text = text[:a] + new_blk + text[b:]
        report.append(f"BIND  {cid} -> {test}")

    for cid, spec in UNBLOCK.items():
        span = block_span(text, cid)
        if not span:
            report.append(f"MISS  {cid}: 条目不存在")
            continue
        a, b = span
        blk = text[a:b]
        if "  unblock:" in blk:
            continue
        lines = ["  unblock:", f"    kind: {spec['kind']}", "    needs:"]
        lines += [f"      - {n}" for n in spec["needs"]]
        lines.append("    steps:")
        lines += [f"      - {s}" for s in spec["steps"]]
        lines.append(f"    verified_without: {spec['verified_without']}")
        block = "\n".join(lines) + "\n"
        new_blk = re.sub(r"(?m)^  status: ", block + "  status: ", blk, count=1)
        text = text[:a] + new_blk + text[b:]
        report.append(f"UNBLK {cid} ({spec['kind']})")

    for line in report:
        print(line)
    if not report:
        print("无事可做：绑定与阻断标注都已在位")

    # 语法自检：解析失败就绝不落盘
    import yaml
    try:
        parsed = yaml.safe_load(text)
        assert len(parsed["capabilities"]) == 61, f"条数异常: {len(parsed['capabilities'])}"
    except Exception as exc:  # noqa: BLE001
        print(f"\n拒绝写入：改动后 YAML 解析失败 -> {exc}")
        return 1

    if args.check:
        print("\n(--check：未写文件)")
        return 0

    REGISTRY.write_text(text, encoding="utf-8")
    print(f"\n已写回 {REGISTRY}（YAML 校验通过，61 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
