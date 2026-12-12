#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三层反检测采集栈：挑战识别 / 引擎选型 / 打码选择 / 端到端离线采集。

设计原则：**能离线断言的都离线断言**。
- 识别层是纯函数 → 用真实页面片段跑 10 类挑战；
- 引擎/求解器选择 → 用环境变量与安装状态驱动，不联网；
- 端到端 → 用 file:// 本地页面（一条正常、一条 Turnstile），不需要外网。

这样 CI 里永远能跑，而"真的过了某个站点"属于发布后的人工验证。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.stealth import (  # noqa: E402
    available_engines, available_solvers, detect, detect_all, extract_sitekey,
    inject_token_js, resolve_chain,
)
from ksk_platform.stealth.challenge import strip_query, unsupported_reason  # noqa: E402
from ksk_platform.stealth.engines import module_installed  # noqa: E402
from ksk_platform.stealth.runner import stealth_fetch, stealth_status_cap  # noqa: E402
from ksk_platform.stealth.solvers import (  # noqa: E402
    SolverUnavailable, available_solvers as solvers_available, pick_provider,
)

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


XSS_FREE = "<html><head><title>正常文章</title></head><body><article><p>" + ("正文" * 600) + "</p></article></body></html>"

FIXTURES = {
    "turnstile": ('<html><body><div class="cf-turnstile" '
                  'data-sitekey="0x4AAAAAAABkMYinukE8nzY"></div></body></html>', "turnstile", "0x4AAAAAAABkMYinukE8nzY"),
    "cloudflare": ('<html><head><title>Just a moment...</title></head><body>'
                   '<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/jsch/v1"></script>'
                   '</body></html>', "cloudflare_challenge", ""),
    "recaptcha2": ('<html><body><div class="g-recaptcha" '
                   'data-sitekey="6Lc_aCMTAAAAABx7u2W0WPXnVbI_v6ZdbM6rYf16"></div>'
                   '<script src="https://www.google.com/recaptcha/api.js"></script></body></html>',
                   "recaptcha_v2", "6Lc_aCMTAAAAABx7u2W0WPXnVbI_v6ZdbM6rYf16"),
    "recaptcha3": ('<html><body><script src="https://www.google.com/recaptcha/api.js?render=6Ld3fCMTAAAAABxxxxxxxxxxxxxxxxxxxxxxxx"></script>'
                   '<script>grecaptcha.execute()</script></body></html>', "recaptcha_v3",
                   "6Ld3fCMTAAAAABxxxxxxxxxxxxxxxxxxxxxxxx"),
    "hcaptcha": ('<html><body><div class="h-captcha" data-sitekey="10000000-ffff-ffff-ffff-000000000001"></div>'
                 '<script src="https://js.hcaptcha.com/1/api.js"></script></body></html>',
                 "hcaptcha", "10000000-ffff-ffff-ffff-000000000001"),
    "geetest": ('<html><body><script src="https://static.geetest.com/static/js/gt.0.4.9.js"></script>'
                '<script>initGeetest({"gt":"019924a82c70bb123aae90d483087bcb"})</script></body></html>',
                "geetest", "019924a82c70bb123aae90d483087bcb"),
    "datadome": ('<html><body><script src="https://geo.captcha-delivery.com/captcha/"></script>'
                 '<div id="datadome-captcha"></div></body></html>', "datadome", ""),
    "aws_waf": ('<html><body><script src="https://captcha.awswaf.com/captcha.js"></script>'
                '<div id="awswaf-captcha"></div></body></html>', "aws_waf", ""),
    "perimeterx": ('<html><body><div id="px-captcha"></div>'
                   '<script>window._pxAppId="PXxxxxxxxx";</script></body></html>', "perimeterx", ""),
    "login": ('<html><body><div class="modal">请登录后继续访问</div></body></html>', "login_wall", ""),
}

API_ENV = ("TWOCAPTCHA_API_KEY", "CAPSOLVER_API_KEY", "NOPECHA_API_KEY")


def clear_keys() -> dict[str, str]:
    saved = {name: os.environ.pop(name, "") for name in API_ENV}
    return saved


def restore_keys(saved: dict[str, str]) -> None:
    for name, value in saved.items():
        if value:
            os.environ[name] = value
        else:
            os.environ.pop(name, None)


def ctx(output: Path, name: str) -> Path:
    target = output / name
    target.mkdir(parents=True, exist_ok=True)
    return target


class Ctx:
    def __init__(self, ws: Path):
        self.workspace = ws
        self.workflow_id = "wf_stealth"
        self.task_id = "t"

    def output_dir(self, name: str) -> Path:
        path = self.workspace / name
        path.mkdir(parents=True, exist_ok=True)
        return path


def main() -> int:
    # ---------------------------------------------------------------- 识别层
    for name, (html, kind, sitekey) in FIXTURES.items():
        found = detect(html)
        ok = found is not None and found.kind == kind
        detail = found.kind if found else "None"
        check(ok, f"detect {name} → {kind}（实际 {detail}）")
        if sitekey and found is not None:
            check(found.sitekey == sitekey,
                  f"sitekey extracted for {name}（{found.sitekey or '空'}）")

    check(detect(XSS_FREE) is None, "正常正文页不被误判为挑战")
    check(detect("<html><body></body></html>") is None, "空页不误判")

    mixed = FIXTURES["turnstile"][0] + FIXTURES["cloudflare"][0]
    kinds = [c.kind for c in detect_all(mixed)]
    check(kinds[:2] == ["cloudflare_challenge", "turnstile"],
          f"多挑战按挡路程度排序（{kinds[:2]}）")
    check(detect(FIXTURES["recaptcha2"][0]).family == "recaptcha", "family 归一到 recaptcha")

    challenge = detect(FIXTURES["turnstile"][0])
    check(challenge.supported, "turnstile 标记为可打码求解")
    check(not detect(FIXTURES["datadome"][0]).supported, "datadome 标记为不可打码（指纹风控）")
    check("指纹" in unsupported_reason(detect(FIXTURES["datadome"][0])),
          "不可求解时给出真实原因")
    check(strip_query("https://a.com/x?token=secret#f") == "https://a.com/x",
          "账本 URL 去 query/fragment")

    # ---------------------------------------------------------------- 引擎层
    engines = available_engines()
    ids = [row["id"] for row in engines]
    check(ids[:4] == ["cloakbrowser", "patchright", "camoufox", "playwright"],
          f"引擎按 rank 排序（{ids[:4]}）")
    check(ids[-1] == "chrome-dump-dom", "Chrome dump-dom 作为无交互兜底")
    one_star = {row["id"]: row["stars"] for row in engines}
    check(one_star["cloakbrowser"] > one_star["camoufox"] > one_star["patchright"],
          "star 数随选型表记录（高 star 不等于排第一，排序看绕过能力）")
    check(all(row["unblock"] for row in engines if not row["installed"]),
          "未安装引擎都带安装命令")
    check(any(row["installed"] for row in engines), "本机至少有一个可用内核")
    chain = resolve_chain("auto")
    check([spec.id for spec in chain] == [i for i in ids[:4]
                                          if module_installed({"cloakbrowser": "cloakbrowser",
                                                               "patchright": "patchright",
                                                               "camoufox": "camoufox",
                                                               "playwright": "playwright"}[i])],
          f"auto 链只含已安装内核（{[s.id for s in chain]}）")
    if not module_installed("cloakbrowser"):
        check(resolve_chain("cloakbrowser") == [], "指定未安装引擎返回空链，不偷偷降级")
    try:
        resolve_chain("nonsense")
        check(False, "未知引擎应报错")
    except ValueError as exc:
        check("unknown engine" in str(exc), "未知引擎报错并列出可选值")

    # ---------------------------------------------------------------- 打码层
    saved = clear_keys()
    try:
        configured = [row["id"] for row in solvers_available() if row["configured"]
                      and row["id"] not in ("click", "human")]
        check(configured == [], "无 key 时没有 API 打码后端")
        try:
            pick_provider(challenge, "auto")
            check(False, "无 key 时应抛 SolverUnavailable")
        except SolverUnavailable as exc:
            envs = (exc.unblock or {}).get("env") or []
            check(exc.unblock.get("kind") == "credential" and len(envs) == 3,
                  f"无 key 报错带 credential unblock（{envs}）")
        try:
            pick_provider(detect(FIXTURES["datadome"][0]), "auto")
            check(False, "datadome 不应有打码后端")
        except SolverUnavailable as exc:
            check(exc.unblock.get("kind") == "manual", "指纹风控给出 manual unblock")

        os.environ["CAPSOLVER_API_KEY"] = "test-key"
        os.environ["TWOCAPTCHA_API_KEY"] = "test-key"
        chosen = pick_provider(challenge, "auto")
        check(chosen == "capsolver", f"多 key 时选单价更低的（{chosen}）")
        try:
            pick_provider(detect(FIXTURES["datadome"][0]), "twocaptcha")
            check(False, "不支持的题面应报错")
        except SolverUnavailable as exc:
            check("不支持" in str(exc) or exc.unblock.get("kind") in ("manual", "capability"),
                  "不支持的题面明确报错")
        check(pick_provider(challenge, "human") == "human", "human 求解器可直接选中")
    finally:
        restore_keys(saved)

    js = inject_token_js(challenge, "TOKEN_ABC")
    check("cf-turnstile-response" in js and "TOKEN_ABC" in js,
          "注入脚本写对 Turnstile 字段并带 token")
    check("g-recaptcha-response" in inject_token_js(detect(FIXTURES["recaptcha2"][0]), "T"),
          "注入脚本写对 reCAPTCHA 字段")

    # ---------------------------------------------------------------- 状态自检
    status = stealth_status_cap({"engine": "auto"})
    for key in ("engines", "engine_chain", "solvers", "configured_api_solvers", "next_steps"):
        check(key in status, f"status 输出包含 {key}")
    check(isinstance(status["next_steps"], list), "status 给出可执行的 next_steps")

    # ---------------------------------------------------------------- 端到端
    if not any(row["installed"] for row in engines if row["id"] != "chrome-dump-dom"):
        print("SKIP 端到端：没有可交互内核")
    else:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            ok_page = ws / "ok.html"
            ok_page.write_text(XSS_FREE, encoding="utf-8")
            ledger = ws / "ledger.jsonl"
            report = stealth_fetch(file=str(ok_page), out_dir=ws / "out", ledger=ledger,
                                   headless=True, challenge_wait_s=1,
                                   solver="twocaptcha")
            check(report["status"] == "OK", f"正常页端到端 OK（{report['status']}）")
            check(report["chars"] > 200 and "正文" in report["text"],
                  f"正文抽取到内容（{report['chars']} chars, engine={report['engine_text']}）")
            check(report["engine"] in {s.id for s in resolve_chain("auto")},
                  f"实际使用内核 {report['engine']}")
            check(Path(report["screenshot"]).is_file(), "截图落盘")
            check(Path(report["html_path"]).is_file(), "HTML 落盘")
            check(ledger.is_file() and json.loads(ledger.read_text().splitlines()[-1])["status"] == "OK",
                  "账本记录本次结果")

            blocked_page = ws / "tt.html"
            blocked_page.write_text(FIXTURES["turnstile"][0], encoding="utf-8")
            blocked = stealth_fetch(file=str(blocked_page), out_dir=ws / "out2", ledger=ledger,
                                    headless=True, challenge_wait_s=1, solver="auto")
            check(blocked["status"] == "BLOCKED", f"Turnstile 无解时如实 BLOCKED（{blocked['status']}）")
            check(any(c["kind"] == "turnstile" for c in blocked["challenges"]),
                  "BLOCKED 报告带挑战类型")
            check((blocked.get("unblock") or {}).get("env"), "BLOCKED 报告带 unblock 环境变量")
            rows = [json.loads(line) for line in ledger.read_text().splitlines()]
            check(len(rows) == 2, f"账本累计两次尝试（{len(rows)}）")
            check(all("?" not in row["url"].split("file://")[-1] for row in rows),
                  "账本不记 query 参数")
            check(all(not row.get("solver_used", "").startswith("twocaptcha") or row["cost_usd"] == 0
                      for row in rows), "无 key 时不产生费用")

            # 能力入口：BLOCKED 必须转成调度层可识别的 CapabilityBlocked
            from ksk_platform.executor import CapabilityBlocked
            from ksk_platform.stealth.runner import stealth_fetch_cap
            try:
                stealth_fetch_cap({"url": "", "file": str(blocked_page), "solver": "auto",
                                   "challenge_wait_s": 1, "headless": True}, Ctx(ws / "cap"))
                check(False, "能力入口遇到 BLOCKED 应抛 CapabilityBlocked")
            except CapabilityBlocked as exc:
                check("STEALTH_BLOCKED" in str(exc), "能力入口抛 STEALTH_BLOCKED")

            # crawler.extract_any 在 force 模式下走 stealth，且失败信息保留 NEEDS_HUMAN
            from ksk_platform.crawler import stealth_mode
            check(stealth_mode({}) in ("off", "auto"), f"默认 stealth 模式合理（{stealth_mode({})}）")
            check(stealth_mode({"stealth": "off"}) == "off", "显式 off 生效")
            check(stealth_mode({"stealth": "force"}) == "force", "显式 force 生效")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for item in failures:
            print("  -", item)
        return 2
    print(f"\nPASS test_ksk_stealth: {checks} checks "
          f"(识别 10 类挑战 / 引擎链 / 打码选择 / 端到端离线采集 / 账本脱敏)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
