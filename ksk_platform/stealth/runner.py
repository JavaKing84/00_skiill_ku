"""编排层：打开页面 → 识别挑战 → 求解/注入 → 复检 → 抽正文。

这个文件回答一个工程问题：**"三层栈到底怎么串起来才不会变成一堆 demo"**。

固定顺序（顺序本身是设计，不要改）：
1. 启动内核（引擎层降级链，失败原因全部记账）
2. 导航一次，然后**允许页面自己跑**（Cloudflare 托管挑战靠真内核跑 JS 就能过）
3. 仍然被拦 → 识别挑战类型 → 视频率/成本选求解器
4. 注入 token 后**复检**，不复检就宣称成功等于没做
5. 抽正文，落盘 html/text/截图，写账本（只记 host 级 URL）

注意边界：本层解决的是"技术上被人机验证挡住了自动化"，不改变数据授权。
只抓有权访问的数据；登录墙需要用户自己在浏览器里登录后用 profile 复用。
"""
from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path
from typing import Any

from ..config import ROOT
from ..executor import CapabilityBlocked
from .challenge import Challenge, detect_all, strip_query, unsupported_reason
from .engines import (available_engines, engine_chain_report, engine_env_default,
                      open_session, resolve_chain)
from .solvers import (SolverError, SolverUnavailable, available_solvers,
                      inject_token_js, pick_provider, solve_challenge)

TURNSTILE_SELECTORS = (
    "#cf-turnstile",
    ".cf-turnstile",
    'iframe[src*="challenges.cloudflare.com"]',
    'iframe[title*="widget"][src*="turnstile"]',
)


def default_ledger() -> Path:
    return Path(os.environ.get("KSK_STEALTH_LEDGER")
                or (ROOT / ".ksk" / "stealth" / "attempts.jsonl"))


def append_ledger(entry: dict, path: str | Path | None = None) -> str:
    target = Path(path) if path else default_ledger()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return str(target)


def _extract_text(html: str, engine: str = "auto") -> tuple[str, str]:
    from ..crawler import _extract_module  # 复用仓库既有的三引擎抽取

    try:
        return _extract_module().extract(html, engine)
    except Exception:  # noqa: BLE001 — 抽取失败不该吃掉整个采集结果
        return "", "none"


def _title(html: str) -> str:
    import re
    match = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
    return re.sub(r"\s+", " ", match.group(1)).strip()[:160] if match else ""


def _looks_like_content(html: str) -> bool:
    from ..crawler import _extract_module

    try:
        text, _ = _extract_module().extract(html, "builtin")
    except Exception:  # noqa: BLE001
        return False
    return len(text.strip()) >= 400


def _click_turnstile(session) -> dict:
    """本地点击 Turnstile 复选框（免费，先试它）。"""
    for box in session.frame_boxes(", ".join(TURNSTILE_SELECTORS)):
        # 复选框固定在 iframe 左侧，点方框中心会点到空白，按比例偏移
        checkbox = {"x": box["x"] + 24, "y": box["y"] + box["height"] / 2 - 6,
                    "width": 12, "height": 12}
        if session.click_box(checkbox):
            session.settle(1200, 900)
            return {"provider": "click", "ok": True, "cost_usd": 0.0,
                    "box": {k: round(v, 1) for k, v in box.items()}}
    return {"provider": "click", "ok": False, "cost_usd": 0.0, "reason": "no turnstile box"}


def _wait_for_clear(session, url: str, *, timeout_s: float, poll_s: float = 2.5) -> dict:
    """等页面自己解除（托管挑战常见），或等人工完成。"""
    deadline = time.time() + max(5.0, timeout_s)
    last: list[dict] = []
    while time.time() < deadline:
        session.settle(800, 600)
        html, title, final = session.html(), session.title(), session.current_url()
        found = detect_all(html, url=url, title=title, final_url=final)
        if not found:
            return {"cleared": True, "challenges": []}
        last = [c.to_dict() for c in found]
        if _looks_like_content(html):
            return {"cleared": True, "challenges": last, "via": "content"}
    return {"cleared": False, "challenges": last}


def stealth_fetch(url: str = "", *, file: str = "", engine: str = "auto", solver: str = "auto",
                  headless: bool = True, proxy: str | None = None, profile: str | None = None,
                  locale: str = "zh-CN", user_agent: str | None = None,
                  timeout_ms: int = 45_000, max_rounds: int = 3,
                  challenge_wait_s: float = 20.0, human_timeout_s: float = 180.0,
                  solve_timeout_s: float = 180.0, extract: bool = True,
                  extract_engine: str = "auto", out_dir: str | Path | None = None,
                  ledger: str | Path | None = None, api_key: str | None = None,
                  screenshot: bool = True) -> dict:
    """执行一次带反检测与人机验证处理的采集。返回结构化报告（不抛业务异常）。"""
    target = url or (Path(file).expanduser().resolve().as_uri() if file else "")
    if not target:
        raise ValueError("stealth_fetch needs url or file")
    started = time.time()
    out = Path(out_dir) if out_dir else (ROOT / ".ksk" / "workspaces" / "stealth")
    out.mkdir(parents=True, exist_ok=True)

    chain = resolve_chain(engine)
    report: dict[str, Any] = {
        "schema": "ksk-stealth-fetch-v1", "url": strip_query(target), "status": "UNKNOWN",
        "requested_engine": engine, "engine": "", "engine_chain": [s.id for s in chain],
        "engine_failures": [], "http_status": None, "rounds": 0,
        "challenges": [], "solver_used": "", "cost_usd": 0.0, "notes": [],
        "unblock": None, "text": "", "chars": 0, "title": "", "engine_text": "",
        "html_len": 0, "elapsed_ms": 0, "screenshot": "", "html_path": "", "text_path": "",
        "ledger_path": "", "blocked_reason": "",
    }
    if not chain:
        report.update(status="BLOCKED",
                      unblock=engine_chain_report(engine)["unblock"],
                      blocked_reason="NO_STEALTH_ENGINE")
        report["elapsed_ms"] = int((time.time() - started) * 1000)
        report["ledger_path"] = append_ledger(report, ledger)
        return report

    session = None
    try:
        session, failures = open_session(engine, headless=headless, proxy=proxy,
                                         profile=profile, user_agent=user_agent,
                                         locale=locale)
        report["engine"] = session.engine
        report["engine_failures"] = failures
        if failures:
            report["notes"].extend(failures)
        report["http_status"] = session.goto(target, timeout_ms=timeout_ms)
        session.settle(1200, 900)  # 先给真内核跑 JS 的机会（C2：带抖动，不用固定 sleep）

        for round_index in range(1, max(1, max_rounds) + 1):
            report["rounds"] = round_index
            html, title, final = session.html(), session.title(), session.current_url()
            challenges = detect_all(html, url=target, title=title, final_url=final)
            report["challenges"] = [c.to_dict() for c in challenges]
            report["title"] = title or report["title"]
            if not challenges:
                break
            primary = challenges[0]

            # ① 托管挑战：给真内核时间自己过（浏览器能跑就过）
            if primary.kind == "cloudflare_challenge":
                cleared = _wait_for_clear(session, target, timeout_s=challenge_wait_s)
                if cleared["cleared"]:
                    report["solver_used"] = report["solver_used"] or "wait-js"
                    continue

            # ② Turnstile 复选框：免费先试
            if primary.family == "turnstile" and solver in ("auto", "click"):
                clicked = _click_turnstile(session)
                if clicked.get("ok"):
                    report["solver_used"] = "click"
                    cleared = _wait_for_clear(session, target, timeout_s=12)
                    if cleared["cleared"]:
                        continue

            # ③ 打码 API / 人工
            try:
                choice = pick_provider(primary, solver, api_key)
            except SolverUnavailable as exc:
                # 无头环境里没人能点，等 180s 是纯浪费：直接如实 BLOCKED
                if not headless and solver in ("auto", "human"):
                    report["notes"].append(f"human 等待 {human_timeout_s:.0f}s：{primary.label}")
                    cleared = _wait_for_clear(session, target, timeout_s=human_timeout_s)
                    if cleared["cleared"]:
                        report["solver_used"] = "human"
                        continue
                report.update(status="BLOCKED", blocked_reason="NEEDS_HUMAN",
                              unblock=exc.unblock)
                report["notes"].append(str(exc))
                break

            if choice == "human" and headless:
                report.update(status="BLOCKED", blocked_reason="HUMAN_REQUIRES_HEADED",
                              unblock={"kind": "mode", "steps": ["加 --headed 或 headless=False",
                                                                 "或配置打码 API key"]})
                break
            if choice == "human":
                print(f"[stealth] 请在弹出的浏览器里完成 {primary.label}，最多 "
                      f"{human_timeout_s:.0f}s；完成后自动继续。", flush=True)
                cleared = _wait_for_clear(session, target, timeout_s=human_timeout_s)
                if cleared["cleared"]:
                    report["solver_used"] = "human"
                    continue
                report.update(status="BLOCKED", blocked_reason="HUMAN_TIMEOUT",
                              unblock={"kind": "human", "steps": ["提高 human_timeout_s",
                                                                  "或改用 API 打码"]})
                break

            try:
                solved = solve_challenge(primary, provider=choice, api_key_override=api_key,
                                         timeout_s=solve_timeout_s)
            except (SolverError, SolverUnavailable) as exc:
                report["notes"].append(f"{choice}: {exc}")
                report.update(status="BLOCKED", blocked_reason="SOLVER_FAILED",
                              unblock=getattr(exc, "unblock", None) or {
                                  "kind": "solver", "steps": ["换 provider", "降低频率后重试"]})
                break

            report["solver_used"] = solved["provider"]
            report["cost_usd"] += float(solved.get("cost_usd") or 0.0)
            if solved.get("token"):
                outcome = session.evaluate(inject_token_js(primary, solved["token"]))
                report["notes"].append(f"inject: {outcome}")
            session.settle(1400, 900)

        html = session.html()
        report["html_len"] = len(html)
        report["title"] = report["title"] or session.title()
        remaining = detect_all(html, url=target, title=report["title"],
                               final_url=session.current_url())
        if remaining:
            primary = remaining[0]
            if report["status"] == "UNKNOWN":
                reason = unsupported_reason(primary) or "挑战仍在页面上"
                report.update(status="BLOCKED", blocked_reason="CHALLENGE_REMAINS")
                report["notes"].append(f"{primary.label}：{reason}")
                if not report["unblock"]:
                    report["unblock"] = {"kind": "challenge", "detail": reason,
                                         "steps": ["提升引擎等级（cloakbrowser）",
                                                   "确认打码 key 与题面类型匹配"]}
        else:
            report["status"] = "OK"

        html_path = out / "page.html"
        html_path.write_text(html, encoding="utf-8", errors="replace")
        report["html_path"] = str(html_path)
        if screenshot and session is not None:
            report["screenshot"] = session.screenshot(out / "page.png")

        if extract and report["status"] == "OK":
            text, engine_used = _extract_text(html, extract_engine)
            report["text"] = text
            report["chars"] = len(text)
            report["engine_text"] = engine_used
            text_path = out / "page.txt"
            text_path.write_text(text, encoding="utf-8")
            report["text_path"] = str(text_path)
            if report["chars"] < 200:
                report["status"] = "EMPTY"
                report["notes"].append("抽取正文 <200 字符，按本库约定视为未成功")
        return report
    except Exception as exc:  # noqa: BLE001 — 内核级异常也要给出结构化结论
        report.update(status="FAILED", blocked_reason=f"{type(exc).__name__}: {exc}"[:300])
        report["elapsed_ms"] = int((time.time() - started) * 1000)
        return report
    finally:
        if session is not None:
            session.close()
        report["elapsed_ms"] = int((time.time() - started) * 1000)
        try:
            report["ledger_path"] = append_ledger(
                {k: report[k] for k in ("schema", "url", "status", "engine", "engine_chain",
                                        "rounds", "solver_used", "cost_usd", "chars",
                                        "elapsed_ms", "blocked_reason", "unblock")}
                | {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "challenge_kinds": [c.get("kind") for c in report["challenges"]]},
                ledger)
        except Exception:  # noqa: BLE001 — 账本失败不影响主结果
            pass


# ------------------------------------------------------------------ capability
def stealth_fetch_cap(input_data: dict | None = None, ctx: Any = None) -> dict:
    """能力入口：``crawler.stealth_fetch``。"""
    data = dict(input_data or {})
    url = str(data.get("url") or "")
    file = str(data.get("file") or "")
    if not url and not file:
        raise ValueError("crawler.stealth_fetch needs url or file")
    out_dir = None
    if ctx is not None and hasattr(ctx, "output_dir"):
        out_dir = ctx.output_dir("stealth")
    report = stealth_fetch(
        url, file=file,
        engine=str(data.get("engine") or engine_env_default()),
        solver=str(data.get("solver") or os.environ.get("KSK_STEALTH_SOLVER") or "auto"),
        headless=bool(data.get("headless", True)),
        proxy=(str(data["proxy"]) if data.get("proxy") else os.environ.get("SKILLKIT_PROXY") or None),
        profile=(str(data["profile"]) if data.get("profile") else None),
        locale=str(data.get("locale") or "zh-CN"),
        timeout_ms=int(data.get("timeout_ms") or 45_000),
        max_rounds=int(data.get("max_rounds") or 3),
        challenge_wait_s=float(data.get("challenge_wait_s") or 20),
        human_timeout_s=float(data.get("human_timeout_s") or 180),
        extract=bool(data.get("extract", True)),
        extract_engine=str(data.get("extract_engine") or "auto"),
        out_dir=out_dir, ledger=data.get("ledger"),
        screenshot=bool(data.get("screenshot", True)),
    )
    if report["status"] == "BLOCKED":
        raise CapabilityBlocked(
            f"STEALTH_BLOCKED: {report['blocked_reason']} @ {report['url']}; "
            f"unblock={json.dumps(report.get('unblock') or {}, ensure_ascii=False)}")
    if report["status"] == "FAILED":
        raise RuntimeError(f"STEALTH_FAILED: {report['blocked_reason']} @ {report['url']}")
    return report


def stealth_status_cap(input_data: dict | None = None, ctx: Any = None) -> dict:
    """能力入口：``crawler.stealth_status``——引擎/求解器可用性自检（不联网）。"""
    engine = str((input_data or {}).get("engine") or engine_env_default())
    chain = engine_chain_report(engine)
    solvers = available_solvers()
    configured = [row["id"] for row in solvers if row["configured"] and row["id"] not in ("click", "human")]
    return {
        "schema": "ksk-stealth-status-v1",
        "engines": available_engines(),
        "engine_chain": chain,
        "solvers": solvers,
        "configured_api_solvers": configured,
        "local_solvers": ["click", "human"],
        "ledger": str(default_ledger()),
        "boundary": "只对有权访问的页面使用；登录墙由用户自行登录后复用 profile",
        "next_steps": ([] if chain["available"] else chain["unblock"]["steps"]) +
                      ([] if configured else ["export TWOCAPTCHA_API_KEY=<key>"
                                              "  # 或 CAPSOLVER_API_KEY / NOPECHA_API_KEY"]),
    }
