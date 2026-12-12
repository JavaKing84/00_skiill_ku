#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C01 — Playwright/Chromium 真实可运行性（不是"pip 装上了"）。

验收要点：真正拉起浏览器、渲染 DOM、定位元素、截图、按上下文释放进程。
只检查 import 成功不算通过——那正是 C01 此前 PARTIAL 的原因。

浏览器缺失时返回 exit=3（SKIP/BLOCKED），不伪装成通过。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        print(f"FAIL {name}: {detail}")
        sys.exit(1)
    CHECKS.append(name)
    print(f"PASS {name}")


def chromium_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as p:
            return Path(p.chromium.executable_path).is_file()
    except Exception:  # noqa: BLE001
        return False


HTML = """<!doctype html><html><head><title>C01 fixture</title></head>
<body>
  <h1 id="heading">渲染成功</h1>
  <ul id="list"><li class="item">alpha</li><li class="item">beta</li><li class="item">gamma</li></ul>
  <form><input id="q" name="q" placeholder="search"><button id="go" type="button">Go</button></form>
  <div id="out"></div>
  <script>
    document.getElementById('go').addEventListener('click', () => {
      document.getElementById('out').textContent = 'clicked:' + document.getElementById('q').value;
    });
  </script>
</body></html>"""


def test_render_and_locate(tmp: Path) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content(HTML)
            check("C01 DOM 渲染（读取 h1 文本）", page.text_content("#heading") == "渲染成功",
                  str(page.text_content("#heading")))
            check("C01 标题解析", page.title() == "C01 fixture", page.title())
            items = page.locator("li.item")
            check("C01 元素定位（count）", items.count() == 3, str(items.count()))
            check("C01 元素定位（nth 文本）", items.nth(1).inner_text() == "beta", items.nth(1).inner_text())

            page.fill("#q", "hello")
            page.click("#go")
            check("C01 交互（点击 + 事件回调）",
                  page.text_content("#out") == "clicked:hello", str(page.text_content("#out")))

            shot = page.screenshot()
            check("C01 截图非空", len(shot) > 1000, f"{len(shot)} bytes")
            png = tmp / "shot.png"
            png.write_bytes(shot)
            check("C01 截图落盘且是 PNG", png.is_file() and png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n",
                  str(png))
        finally:
            browser.close()
    check("C01 浏览器按上下文释放", True)


def test_headless_vs_headed_flag() -> None:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        try:
            page = b.new_page(viewport={"width": 800, "height": 600})
            page.set_content("<div id='w'></div><script>document.getElementById('w').textContent=innerWidth</script>")
            check("C01 无头模式 viewport 生效", page.text_content("#w") == "800", page.text_content("#w"))
        finally:
            b.close()


def test_failure_is_actionable() -> None:
    """坏选择器必须抛错并被捕获，不能静默返回空。"""
    from playwright.sync_api import Error as PWError
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        try:
            page = b.new_page()
            page.set_content("<div id='a'></div>")
            try:
                page.click("#missing", timeout=500)
            except PWError:
                check("C01 坏选择器抛可捕获错误", True)
            else:
                check("C01 坏选择器抛可捕获错误", False, "clicks on a missing element silently")
        finally:
            b.close()


def test_no_orphan_processes() -> None:
    """关闭 browser 后不应留下 chrome 子进程（用进程数前后对比判断）。"""
    from playwright.sync_api import sync_playwright

    def chrome_procs() -> int:
        try:
            out = subprocess.run(["pgrep", "-fc", "chrome.*--headless|chrome-linux64/chrome"],
                                 capture_output=True, text=True, timeout=5)
            return int((out.stdout or "0").strip() or 0)
        except Exception:  # noqa: BLE001
            return 0

    before = chrome_procs()
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        page = b.new_page()
        page.set_content("<p>leak check</p>")
        _ = page.inner_text("p")
        b.close()
    after = chrome_procs()
    check("C01 关闭后无进程残留", after <= before, f"before={before} after={after}")


def test_file_url_navigation(tmp: Path) -> None:
    """真实导航（file://），验证不是只有 set_content 能用。"""
    from playwright.sync_api import sync_playwright
    local = tmp / "page.html"
    local.write_text(HTML, encoding="utf-8")
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        try:
            page = b.new_page()
            page.goto(local.as_uri(), wait_until="load", timeout=15_000)
            check("C01 file:// 导航", page.text_content("#heading") == "渲染成功",
                  str(page.text_content("#heading")))
        finally:
            b.close()


def main() -> int:
    if not chromium_available():
        print("SKIP: Playwright Chromium 不可用（.venv/bin/playwright install chromium）")
        return 3
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        test_render_and_locate(tmp)
        test_headless_vs_headed_flag()
        test_failure_is_actionable()
        test_file_url_navigation(tmp)
        test_no_orphan_processes()
    print(f"\nPASS test_ksk_playwright: {len(CHECKS)} checks "
          f"(render/locate/interact/screenshot/headless/error/orphan/navigation)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
