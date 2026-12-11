#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Crawler site adapters + TechRadar GitHub collector (real HTTP on localhost)."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.crawler import site_probe_cap  # noqa: E402
from ksk_platform.techradar import collect_github_cap  # noqa: E402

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
        self.workflow_id = "wf_collect"
        self.task_id = "t"

    def output_dir(self, name: str) -> Path:
        path = self.workspace / name
        path.mkdir(parents=True, exist_ok=True)
        return path


SSR = ("<html><head><title>SSR 文章</title>"
       "<script type=\"application/ld+json\">{\"@type\":\"Article\"}</script></head>"
       "<body><article><p>" + ("公开正文，可被服务端渲染直接抽取。 " * 200) + "</p></article></body></html>")
SPA = ("<html><head><title>SPA</title></head><body><div id=\"app\"></div>"
       "<script id=\"__NEXT_DATA__\" type=\"application/json\">{}</script></body></html>")
CAPTCHA = "<html><head><title>安全验证</title></head><body>请完成人机验证后继续访问</body></html>"
GITHUB = {"total_count": 2, "items": [
    {"full_name": "demo/agent-one", "html_url": "https://github.com/demo/agent-one",
     "description": "first real repo", "stargazers_count": 120, "forks_count": 8,
     "updated_at": "2026-12-01T00:00:00Z", "language": "Python", "topics": ["agent"]},
    {"full_name": "demo/agent-two", "html_url": "https://github.com/demo/agent-two",
     "description": "second real repo", "stargazers_count": 80, "forks_count": 5,
     "updated_at": "2026-12-02T00:00:00Z", "language": "Go", "topics": ["mcp"]},
]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence
        pass

    def _send(self, body: str, ctype: str = "text/html; charset=utf-8", code: int = 200):
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/page-ssr"):
            self._send(SSR)
        elif self.path.startswith("/page-spa"):
            self._send(SPA)
        elif self.path.startswith("/page-captcha"):
            self._send(CAPTCHA)
        elif self.path.startswith("/search/repositories"):
            self._send(json.dumps(GITHUB), "application/json")
        elif self.path.startswith("/robots.txt"):
            self._send("", "text/plain", 404)
        else:
            self._send("not found", "text/plain", 404)


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        ssr = site_probe_cap({"url": f"{base}/page-ssr"}, Ctx(ws / "ssr"))
        check(ssr["render_layer"] == "ssr" and ssr["profile"]["id"] == "ssr",
              f"SSR page selects ssr adapter ({ssr['render_layer']}/{ssr['profile']['id']})")
        check(ssr["profile"].get("extractor") == "crawler.article_json",
              "ssr profile points to crawler.article_json")

        spa = site_probe_cap({"url": f"{base}/page-spa"}, Ctx(ws / "spa"))
        check(spa["render_layer"] == "spa-shell" and spa["profile"]["id"] == "spa",
              f"SPA page selects spa adapter ({spa['render_layer']}/{spa['profile']['id']})")

        cap = site_probe_cap({"url": f"{base}/page-captcha"}, Ctx(ws / "cap"))
        check(cap["profile"]["id"] == "stop", "captcha page stops instead of bypassing")

        db = ws / "intel.db"
        collect = collect_github_cap({"query": "agent", "limit": 2, "db": str(db),
                                      "base_url": base}, Ctx(ws / "gh1"))
        check(collect["fetched"] == 2 and collect["inserted"] == 2 and collect["entries"] == 2,
              f"GitHub collector persisted 2 entries ({collect['inserted']}/{collect['entries']})")
        again = collect_github_cap({"query": "agent", "limit": 2, "db": str(db),
                                    "base_url": base}, Ctx(ws / "gh2"))
        check(again["duplicates"] == 2 and again["entries"] == 2,
              "second collection is deduplicated")
        check(Path(again["report_path"]).exists(), "collector report written")

    server.shutdown()
    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_collectors: {checks} checks (site profiles + GitHub collection)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
