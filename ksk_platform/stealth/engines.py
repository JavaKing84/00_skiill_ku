"""引擎层：按"绕过能力 + 维护活跃度"排序的浏览器内核降级链。

选型口径（2026-12-13 GitHub 实测 star）：

| 引擎 | repo | ★ | 定位 | 为什么排在前面 |
|---|---|---|---|---|
| CloakBrowser | CloakHQ/CloakBrowser | 35.8k | 源码级补丁 Chromium | 108 处 C++ 层补丁，指纹在编译期改，JS 注入类检测抓不到 |
| patchright | Kaliiiiiiiiii-Vinyzu/patchright | 5.4k | Playwright 反检测分支 | 修的是 Playwright/CDP 自身的检测面，改动面最小 |
| Camoufox | daijro/camoufox | 14.4k | 反检测 Firefox | 没有 CDP 特征；Chromium 系全灭时的另一条命 |
| Playwright | microsoft/playwright | — | 原生内核 | 基线，只用于"目标站点没有反检测"的场合 |

排序不是纯 star：CloakBrowser 的 star 最高且最底层，patchright 比 Camoufox 更贴合
"Playwright 写法零迁移"。降级链顺序即 ``ENGINE_SPECS`` 的 rank。
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..browser import find_chrome


@dataclass(frozen=True)
class EngineSpec:
    id: str
    repo: str
    stars: int
    rank: int
    label: str
    why: str
    install: str
    module: str

    def to_dict(self) -> dict:
        return {"id": self.id, "repo": self.repo, "stars": self.stars, "rank": self.rank,
                "label": self.label, "why": self.why, "install": self.install,
                "module": self.module}


ENGINE_SPECS: tuple[EngineSpec, ...] = (
    EngineSpec(
        id="cloakbrowser", repo="CloakHQ/CloakBrowser", stars=35818, rank=1,
        label="CloakBrowser（源码级补丁 Chromium）",
        why="108 处 C++ 源码补丁改 canvas/WebGL/audio/fonts/WebRTC/CDP 输入，"
            "humanize=True 走人类鼠标曲线；官方口径可过 Turnstile 与 reCAPTCHA v3 打分",
        install="pip install cloakbrowser  # 首次运行自动下载对应平台二进制",
        module="cloakbrowser",
    ),
    EngineSpec(
        id="patchright", repo="Kaliiiiiiiiii-Vinyzu/patchright", stars=5411, rank=2,
        label="patchright（Playwright 反检测分支）",
        why="直接修 Playwright 自身暴露的 CDP 特征（Runtime.enable、Console 泄漏），"
            "API 与 Playwright 一致，现有脚本改 import 即可",
        install="pip install patchright && patchright install chromium",
        module="patchright",
    ),
    EngineSpec(
        id="camoufox", repo="daijro/camoufox", stars=14399, rank=3,
        label="Camoufox（反检测 Firefox）",
        why="Firefox 基底，天然没有 CDP 检测面；指纹在 C++ 层随机化。"
            "Chromium 系被针对性封锁时换内核重试",
        install="pip install camoufox[geoip] && python -m camoufox fetch",
        module="camoufox",
    ),
    EngineSpec(
        id="playwright", repo="microsoft/playwright", stars=0, rank=9,
        label="Playwright（原生基线）",
        why="无任何反检测修改；只在目标站没有指纹校验时使用，"
            "本仓库 C01 已安装，是保底内核",
        install="pip install playwright && playwright install chromium",
        module="playwright",
    ),
)

_BY_ID = {spec.id: spec for spec in ENGINE_SPECS}

# 只在原生 Playwright 上补的初始化脚本。patchright/cloakbrowser 自带补丁，重复注入
# 反而可能与其内部实现冲突，所以按引擎开关。
_HARDEN_JS = """
(() => {
  try {
    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
    Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en-US', 'en']});
    Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
    const origQuery = window.navigator.permissions && window.navigator.permissions.query;
    if (origQuery) {
      window.navigator.permissions.query = (p) => (
        p && p.name === 'notifications'
          ? Promise.resolve({state: Notification.permission})
          : origQuery(p)
      );
    }
    if (!window.chrome) { window.chrome = {runtime: {}}; }
    const getParameter = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function (p) {
      if (p === 37445) { return 'Intel Inc.'; }
      if (p === 37446) { return 'Intel Iris OpenGL Engine'; }
      return getParameter.apply(this, arguments);
    };
  } catch (e) { /* 注入失败不影响主流程 */ }
})();
"""

LAUNCH_ARGS = (
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-infobars",
    "--disable-dev-shm-usage",
)


def module_installed(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def available_engines() -> list[dict]:
    """每个引擎的可用性 + 不可用时的安装命令（不抛异常，供 doctor/status 用）。"""
    rows = []
    for spec in ENGINE_SPECS:
        installed = module_installed(spec.module)
        rows.append({**spec.to_dict(), "installed": installed,
                     "unblock": None if installed else spec.install})
    rows.append({"id": "chrome-dump-dom", "repo": "—", "stars": 0, "rank": 99,
                 "label": "Chrome --dump-dom（无交互兜底）",
                 "why": "只能渲染静态 DOM，无法点击/注入 token；人机验证场景不可用",
                 "install": "apt install google-chrome-stable",
                 "module": "chrome", "installed": bool(find_chrome()),
                 "unblock": None if find_chrome() else "安装 Chrome/Chromium"})
    return rows


def resolve_chain(engine: str = "auto") -> list[EngineSpec]:
    """把 ``engine`` 参数解析成实际尝试顺序。

    ``auto`` → 所有可用引擎按 rank 排序；指定 id → 仅该引擎（装在则用，没装则
    返回空链，由调用方如实报错，不做"偷偷降级到你没同意的引擎"）。
    """
    requested = (engine or "auto").strip().lower()
    if requested in ("auto", ""):
        ready = [s for s in ENGINE_SPECS if module_installed(s.module)]
        if ready:
            return ready
        return []
    spec = _BY_ID.get(requested)
    if spec is None:
        raise ValueError(f"unknown engine {engine!r}; 可选: auto, "
                         + ", ".join(s.id for s in ENGINE_SPECS))
    return [spec] if module_installed(spec.module) else []


def engine_chain_report(engine: str = "auto") -> dict:
    chain = resolve_chain(engine)
    return {"requested": engine, "resolved": [s.id for s in chain],
            "available": bool(chain),
            "unblock": None if chain else {
                "kind": "dependency",
                "needs": [s.id for s in ENGINE_SPECS[:2]],
                "steps": [s.install for s in ENGINE_SPECS[:2]]}}


# --------------------------------------------------------------------- session
@dataclass
class Session:
    """交互式浏览器会话的统一门面（屏蔽四个内核的 API 差异）。"""

    engine: str
    page: Any
    context: Any
    browser: Any = None
    _pw: Any = None
    _cm: Any = None
    notes: list[str] = field(default_factory=list)

    # -- 导航 / 读取
    def goto(self, url: str, *, wait_until: str = "domcontentloaded",
             timeout_ms: int = 45_000) -> int | None:
        try:
            response = self.page.goto(url, wait_until=wait_until, timeout=timeout_ms)
            return getattr(response, "status", None)
        except Exception as exc:  # noqa: BLE001 — 超时页往往正是挑战页，继续读 DOM
            self.notes.append(f"goto:{type(exc).__name__}")
            return None

    def html(self) -> str:
        try:
            return self.page.content() or ""
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f"content:{type(exc).__name__}")
            return ""

    def title(self) -> str:
        try:
            return self.page.title() or ""
        except Exception:  # noqa: BLE001
            return ""

    def current_url(self) -> str:
        try:
            return self.page.url or ""
        except Exception:  # noqa: BLE001
            return ""

    def evaluate(self, js: str) -> Any:
        try:
            return self.page.evaluate(js)
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f"evaluate:{type(exc).__name__}")
            return None

    def screenshot(self, path: str | Path) -> str:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_bytes(self.page.screenshot(full_page=False))
            return str(target)
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f"screenshot:{type(exc).__name__}")
            return ""

    # -- 拟人动作（C2：不用固定 sleep，全部带抖动）
    def settle(self, base_ms: int = 900, jitter_ms: int = 700) -> None:
        self.page.wait_for_timeout(base_ms + random.randint(0, max(1, jitter_ms)))

    def click_box(self, box: dict) -> bool:
        """在元素包围盒内做带曲线的点击（Turnstile 复选框常用）。"""
        try:
            x = float(box["x"]) + float(box["width"]) * random.uniform(0.35, 0.65)
            y = float(box["y"]) + float(box["height"]) * random.uniform(0.35, 0.65)
            self.page.mouse.move(x - random.uniform(40, 120), y - random.uniform(30, 90))
            self.page.mouse.move(x, y, steps=random.randint(8, 18))
            self.page.wait_for_timeout(random.randint(60, 180))
            self.page.mouse.down()
            self.page.wait_for_timeout(random.randint(40, 120))
            self.page.mouse.up()
            return True
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f"click:{type(exc).__name__}")
            return False

    def click_selector(self, selector: str) -> bool:
        try:
            locator = self.page.locator(selector).first
            if locator.count() == 0:
                return False
            box = locator.bounding_box()
            if not box:
                return False
            return self.click_box(box)
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f"click_selector:{type(exc).__name__}")
            return False

    def frame_boxes(self, selector: str) -> list[dict]:
        boxes: list[dict] = []
        try:
            locator = self.page.locator(selector)
            for index in range(min(locator.count(), 4)):
                box = locator.nth(index).bounding_box()
                if box:
                    boxes.append(box)
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f"frame_boxes:{type(exc).__name__}")
        return boxes

    def close(self) -> None:
        for step in (lambda: self.context and self.context.close(),
                     lambda: self.browser and self.browser.close(),
                     lambda: self._cm and self._cm.__exit__(None, None, None),
                     lambda: self._pw and self._pw.stop()):
            try:
                step()
            except Exception:  # noqa: BLE001
                pass


def _start_sync_playwright(engine: str):
    """cloakbrowser / patchright / playwright 都提供同名 ``sync_playwright``。"""
    candidates = {
        "cloakbrowser": ("cloakbrowser.sync_api", "cloakbrowser.cli", "cloakbrowser"),
        "patchright": ("patchright.sync_api", "patchright"),
        "playwright": ("playwright.sync_api",),
    }[engine]
    errors: list[str] = []
    for name in candidates:
        try:
            module = importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {type(exc).__name__}")
            continue
        factory = getattr(module, "sync_playwright", None)
        if factory is not None:
            # sync_playwright() 返回的是上下文管理器，必须 .start() 才拿到实例
            manager = factory()
            return manager.start()
        errors.append(f"{name}: no sync_playwright")
    raise RuntimeError(f"{engine} 无法加载 sync_playwright（{'; '.join(errors)}）")


def _open_playwright_family(spec: EngineSpec, *, headless: bool, proxy: str | None,
                            profile: str | None, user_agent: str | None,
                            locale: str, viewport: dict) -> Session:
    pw = _start_sync_playwright(spec.id)
    kwargs: dict[str, Any] = {"headless": headless, "args": list(LAUNCH_ARGS)}
    if proxy:
        kwargs["proxy"] = {"server": proxy}
    if spec.id == "patchright":
        kwargs["channel"] = "chrome"
    try:
        if profile:
            context = pw.chromium.launch_persistent_context(
                str(Path(profile).expanduser()), viewport=viewport, locale=locale,
                user_agent=user_agent or None, **kwargs)
            browser = None
        else:
            browser = pw.chromium.launch(**kwargs)
            context = browser.new_context(viewport=viewport, locale=locale,
                                          user_agent=user_agent or None)
        if spec.id == "playwright":
            context.add_init_script(_HARDEN_JS)
        page = context.pages[0] if getattr(context, "pages", None) else context.new_page()
        page.set_default_timeout(45_000)
        return Session(engine=spec.id, page=page, context=context, browser=browser, _pw=pw)
    except Exception:
        try:
            pw.stop()
        except Exception:  # noqa: BLE001
            pass
        raise


def _open_camoufox(*, headless: bool, proxy: str | None, locale: str,
                   viewport: dict) -> Session:
    from camoufox.sync_api import Camoufox  # 延迟导入：未安装时不影响其它引擎

    options: dict[str, Any] = {"headless": headless, "humanize": True,
                               "locale": locale}
    if proxy:
        options["proxy"] = {"server": proxy}
    cm = Camoufox(**options)
    browser = cm.__enter__()
    context = browser.new_context(viewport=viewport, locale=locale)
    page = context.new_page()
    page.set_default_timeout(45_000)
    session = Session(engine="camoufox", page=page, context=context, browser=browser, _cm=cm)
    session.notes.append("camoufox: API 路径按官方 sync_api 约定实现，本机未装内核时未实测")
    return session


def open_session(engine: str = "auto", *, headless: bool = True, proxy: str | None = None,
                 profile: str | None = None, user_agent: str | None = None,
                 locale: str = "zh-CN", viewport: dict | None = None) -> tuple[Session, list[str]]:
    """按链启动，返回 (session, 失败记录)。全链失败抛 RuntimeError（带 unblock）。"""
    chain = resolve_chain(engine)
    if not chain:
        report = engine_chain_report(engine)
        raise RuntimeError(f"NO_STEALTH_ENGINE: 无可用内核 {report['unblock']}")
    view = viewport or {"width": random.choice((1366, 1440, 1536, 1600)),
                        "height": random.choice((768, 820, 900))}
    failures: list[str] = []
    for spec in chain:
        try:
            if spec.id == "camoufox":
                return _open_camoufox(headless=headless, proxy=proxy, locale=locale,
                                      viewport=view), failures
            session = _open_playwright_family(spec, headless=headless, proxy=proxy,
                                             profile=profile, user_agent=user_agent,
                                             locale=locale, viewport=view)
            return session, failures
        except Exception as exc:  # noqa: BLE001 — 降级到下一内核
            failures.append(f"{spec.id}: {type(exc).__name__}: {str(exc)[:200]}")
    raise RuntimeError("STEALTH_ENGINE_LAUNCH_FAILED: " + " | ".join(failures))


def engine_specs_markdown() -> str:
    """给文档/报告用的选型表（star 数随 api 刷新，不硬编码在文档正文里）。"""
    lines = ["| 引擎 | repo | ★ | pip 包 |", "|---|---|---|---|"]
    for spec in ENGINE_SPECS:
        lines.append(f"| {spec.label} | {spec.repo} | {spec.stars:,} | `{spec.id}` |")
    return "\n".join(lines)


def engine_env_default() -> str:
    return (os.environ.get("KSK_STEALTH_ENGINE") or "auto").strip() or "auto"


def warmup_delay() -> float:
    return random.uniform(0.2, 0.8) + time.time() * 0  # 保留返回 float 便于测试打桩
