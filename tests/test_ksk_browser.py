#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Real Chrome SPA rendering: static/JS/delayed/empty/captcha/timeout/cleanup."""
from __future__ import annotations

import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.browser import find_chrome, render_dom  # noqa: E402
from ksk_platform.crawler import extract_any_cap, spa_render_cap  # noqa: E402
from ksk_platform.executor import CapabilityBlocked  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


class Ctx:
    def __init__(self, ws: Path):
        self.workspace = ws
        self.workflow_id = "wf_browser"
        self.task_id = "t"

    def output_dir(self, name: str) -> Path:
        path = self.workspace / name
        path.mkdir(parents=True, exist_ok=True)
        return path


STATIC = ("<html><head><title>Static</title></head><body><article><p>"
          + ("服务端渲染正文，可直接抽取。 " * 160) + "</p></article></body></html>")
SPA = ("<html><head><title>SPA</title></head><body><div id='app'>loading</div>"
       "<script>setTimeout(function(){document.getElementById('app').innerHTML='<p>"
       + ("JS_RENDERED_BODY " * 80) + "</p>';},150);</script></body></html>")
DELAYED = ("<html><head><title>Delayed</title></head><body><div id='app'>wait</div>"
           "<script>setTimeout(function(){document.getElementById('app').textContent='"
           + ("DELAYED_BODY " * 80) + "';},1200);</script></body></html>")
EMPTY = "<html><body></body></html>"
CAPTCHA = "<html><head><title>安全验证</title></head><body>请完成人机验证后继续访问</body></html>"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, body: str, code: int = 200):
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/static"):
            self._send(STATIC)
        elif self.path.startswith("/delayed"):
            self._send(DELAYED)
        elif self.path.startswith("/spa"):
            self._send(SPA)
        elif self.path.startswith("/empty"):
            self._send(EMPTY)
        elif self.path.startswith("/captcha"):
            self._send(CAPTCHA)
        elif self.path.startswith("/slow"):
            time.sleep(30)
            self._send(STATIC)
        else:
            self._send("not found", 404)


def main() -> int:
    check(bool(find_chrome()), f"real Chrome available ({find_chrome()})")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    before_profiles = set(Path("/tmp").glob("ksk_chrome_*"))

    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        static = extract_any_cap({"url": f"{base}/static"}, Ctx(ws / "static"))
        check(static["kind"] in ("ssr", "static") and static["chars"] > 800,
              f"SSR extracted directly ({static['kind']}, {static['chars']} chars)")

        spa = extract_any_cap({"url": f"{base}/spa", "wait_ms": 3000}, Ctx(ws / "spa"))
        check(spa["kind"] == "spa" and "JS_RENDERED_BODY" in spa["text"],
              f"SPA rendered through Chrome ({spa['kind']}, {spa['chars']} chars)")
        check(spa["browser"].endswith("google-chrome"), f"browser reported ({spa['browser']})")

        delayed = spa_render_cap({"url": f"{base}/delayed", "wait_ms": 5000,
                                  "timeout": 30}, Ctx(ws / "delayed"))
        check("DELAYED_BODY" in delayed["text"],
              f"delayed JavaScript rendered ({delayed['chars']} chars)")

        empty = extract_any_cap({"url": f"{base}/empty"}, Ctx(ws / "empty"))
        check(empty["status"] == "EMPTY" and empty["chars"] == 0,
              f"empty body reported honestly (status={empty['status']})")

        try:
            extract_any_cap({"url": f"{base}/captcha"}, Ctx(ws / "captcha"))
            check(False, "captcha must not be bypassed")
        except CapabilityBlocked as exc:
            check("NEEDS_HUMAN" in str(exc), f"captcha returns NEEDS_HUMAN ({exc})")

        timeout = render_dom(f"{base}/slow", timeout=2, virtual_time_ms=1000)
        check(not timeout["ok"] and timeout["error_kind"] == "timeout",
              f"timeout is reported ({timeout['error_kind']})")

        broken = render_dom(f"{base}/static", timeout=10, chrome="/bin/false")
        check(not broken["ok"] and broken["error_kind"] == "chrome_exit",
              f"browser failure is reported ({broken['error_kind']})")

    server.shutdown()
    time.sleep(0.3)
    after_profiles = set(Path("/tmp").glob("ksk_chrome_*"))
    check(after_profiles == before_profiles,
          f"temporary Chrome profiles cleaned ({len(after_profiles - before_profiles)} left)")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for item in failures:
            print("  -", item)
        return 2
    print(f"\nPASS test_ksk_browser: {checks} checks (SSR/SPA/delayed/empty/captcha/timeout/cleanup)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
