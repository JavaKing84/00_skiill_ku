"""Stealth collection stack — 三层反检测采集执行层。

分层（对应 CAPABILITY_REGISTRY.yaml 的 crawler.stealth_* 能力）：

1. **引擎层** ``engines``  —— CloakBrowser / patchright / Camoufox / Playwright / Chrome
   按"绕过能力 + 维护活跃度"排序，逐个降级启动，绝不静默失败。
2. **识别人机验证** ``challenge`` —— 纯字符串正则判定挑战类型并抽 sitekey，
   不依赖浏览器，可离线单测（这是本层能被验证的关键）。
3. **打码层** ``solvers`` —— 2Captcha / CapSolver / NopeCHA / 本地点击 / 人工接管，
   只走官方 API，key 从环境变量读，永远不落盘。
4. **编排** ``runner`` —— 打开页面 → 检测 → 求解 → 注入 token → 复检 → 抽正文。

设计约束（与 ``01_crawler/SKILL.md`` 一致）：
- 默认 ``auto``：只有检测到挑战**且**存在可用求解器时才升级，否则如实返回 BLOCKED；
- 每一层失败都带 ``unblock``（缺什么、怎么装），不返回"失败的沉默"；
- 账本只记 host 级 URL 与求解器名，不记 token、cookie、query 参数值。
"""
from __future__ import annotations

from .challenge import Challenge, detect, detect_all, extract_sitekey, strip_query
from .engines import (ENGINE_SPECS, Session, available_engines, engine_specs_markdown,
                      open_session, resolve_chain)
from .solvers import SolverUnavailable, available_solvers, inject_token_js, solve_challenge

__all__ = [
    "Challenge", "detect", "detect_all", "extract_sitekey", "strip_query",
    "ENGINE_SPECS", "Session", "available_engines", "engine_specs_markdown",
    "open_session", "resolve_chain",
    "SolverUnavailable", "available_solvers", "inject_token_js", "solve_challenge",
]
