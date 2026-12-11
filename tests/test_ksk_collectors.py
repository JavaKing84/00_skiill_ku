#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Crawler adapters + all TechRadar source collectors (real HTTP on localhost)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.crawler import site_probe_cap  # noqa: E402
from ksk_platform.techradar import (  # noqa: E402
    collect_folo_cap, collect_github_cap, collect_github_issues_cap,
    collect_reddit_cap, collect_stackoverflow_cap,
)
from ksk_platform.techradar_collectors import CollectorError  # noqa: E402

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
ISSUES = {"items": [{"html_url": "https://github.com/demo/agent-one/issues/1",
                     "title": "403 error", "body": "traceback", "user": {"login": "u"},
                     "created_at": "2026-12-01T00:00:00Z", "labels": [{"name": "bug"}],
                     "comments": 2, "state": "open",
                     "repository_url": "https://api.github.com/repos/demo/agent-one"}]}
STACK = {"items": [{"link": "https://stackoverflow.com/q/1", "title": "How to",
                    "body": "<p>body</p>", "owner": {"display_name": "u"},
                    "creation_date": 1764800000, "tags": ["python"], "score": 3,
                    "answer_count": 1, "is_answered": True}]}
REDDIT = {"data": {"children": [{"data": {
    "title": "Post", "permalink": "/r/test/comments/x", "selftext": "text",
    "author": "u", "created_utc": 1764800000, "score": 5, "num_comments": 2,
    "subreddit": "test", "link_flair_text": "tech"}}]}}
FOLO_SUBS = [{"id": "f1", "title": "Feed One"}]
FOLO_ENTRIES = {"code": 0, "data": [{
    "url": "https://example.com/e1", "title": "Entry", "content": "<p>content</p>",
    "author": "a", "publishedAt": "2026-12-01T00:00:00Z"}]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, body: str, ctype: str = "text/html; charset=utf-8", code: int = 200):
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _json(self, payload, code: int = 200):
        self._send(json.dumps(payload), "application/json", code)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if self.path.startswith("/api/v1/access_token"):
            if not self.headers.get("Authorization", "").startswith("Basic "):
                return self._json({"error": "401"}, 401)
            return self._json({"access_token": "tok", "token_type": "bearer"})
        if self.path.startswith("/entries"):
            return self._json(FOLO_ENTRIES)
        self._json({"error": "404"}, 404)

    def do_GET(self):
        if self.path.startswith("/page-ssr"):
            self._send(SSR)
        elif self.path.startswith("/page-spa"):
            self._send(SPA)
        elif self.path.startswith("/page-captcha"):
            self._send(CAPTCHA)
        elif self.path.startswith("/authfail/search/issues"):
            self._json({"message": "Bad credentials"}, 401)
        elif self.path.startswith("/search/repositories"):
            self._json(GITHUB)
        elif self.path.startswith("/search/issues"):
            self._json(ISSUES)
        elif self.path.startswith("/2.3/questions"):
            self._json(STACK)
        elif self.path.startswith("/r/test/new"):
            if self.headers.get("Authorization") != "Bearer tok":
                return self._json({"error": "401"}, 401)
            self._json(REDDIT)
        elif self.path.startswith("/subscriptions"):
            self._json(FOLO_SUBS)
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

        issues = collect_github_issues_cap({"query": "403", "limit": 2, "db": str(db),
                                            "base_url": base}, Ctx(ws / "gi"))
        check(issues["inserted"] == 1 and issues["entries"] == 3,
              f"GitHub Issues collector inserted ({issues['inserted']}/{issues['entries']})")

        stack = collect_stackoverflow_cap({"tags": ["python"], "limit": 2, "db": str(db),
                                           "base_url": base}, Ctx(ws / "so"))
        check(stack["inserted"] == 1, f"Stack Overflow collector inserted ({stack['inserted']})")

        old_id, old_secret = os.environ.get("REDDIT_CLIENT_ID"), os.environ.get("REDDIT_CLIENT_SECRET")
        os.environ["REDDIT_CLIENT_ID"] = "cid"
        os.environ["REDDIT_CLIENT_SECRET"] = "secret"
        try:
            reddit = collect_reddit_cap(
                {"subreddit": "test", "limit": 2, "db": str(db), "base_url": base,
                 "token_url": f"{base}/api/v1/access_token"}, Ctx(ws / "rd"))
            check(reddit["inserted"] == 1 and reddit["auth"] == "oauth",
                  f"Reddit OAuth collector inserted ({reddit['inserted']})")
        finally:
            for key, value in (("REDDIT_CLIENT_ID", old_id),
                               ("REDDIT_CLIENT_SECRET", old_secret)):
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

        try:
            collect_reddit_cap({"subreddit": "test", "db": str(db), "base_url": base,
                                "token_url": f"{base}/api/v1/access_token"}, Ctx(ws / "rd2"))
            check(False, "missing Reddit credentials must fail explicitly")
        except CollectorError as exc:
            check(exc.code == "CREDENTIAL_MISSING", f"Reddit missing credential ({exc.code})")

        try:
            collect_github_issues_cap({"query": "x", "db": str(db),
                                       "base_url": f"{base}/authfail"}, Ctx(ws / "auth"))
            check(False, "401 must fail explicitly")
        except CollectorError as exc:
            check(exc.code == "AUTH_FAILED", f"auth failure classified ({exc.code})")

        old_folo = os.environ.get("FOLO_SESSION_TOKEN")
        os.environ["FOLO_SESSION_TOKEN"] = "tok"
        try:
            folo = collect_folo_cap({"limit": 2, "db": str(db), "base_url": base,
                                     "max_feeds": 1}, Ctx(ws / "folo"))
            check(folo["inserted"] == 1, f"Folo collector inserted ({folo['inserted']})")
        finally:
            if old_folo is None:
                os.environ.pop("FOLO_SESSION_TOKEN", None)
            else:
                os.environ["FOLO_SESSION_TOKEN"] = old_folo

        try:
            collect_folo_cap({"limit": 1, "db": str(db), "base_url": base}, Ctx(ws / "folo2"))
            check(False, "missing Folo token must fail explicitly")
        except CollectorError as exc:
            check(exc.code == "CREDENTIAL_MISSING", f"Folo missing credential ({exc.code})")

    server.shutdown()
    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for item in failures:
            print("  -", item)
        return 2
    print(f"\nPASS test_ksk_collectors: {checks} checks "
          "(site profiles + 5 collectors + credential/auth errors)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
