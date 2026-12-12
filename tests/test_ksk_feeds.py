#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C07/C08 公开订阅后端：RSS / Atom / RDF 解析、去重、失败隔离、统一结构。

全部离线：解析用内联 fixture，抓取用 fake transport。真实网络只作为可选的
``--live`` 附加检查，不参与判定——避免把"今天这个源恰好可达"当成能力通过。
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "_shared"))

from skillkit.feeds import (  # noqa: E402
    BUILTIN_FEEDS,
    FeedParseError,
    fetch_feed,
    items_to_records,
    load_feed_config,
    normalize_time,
    parse_feed,
    strip_html,
)
from skillkit.http import FetchError, HttpClient  # noqa: E402
from skillkit.inteldb import IntelDB  # noqa: E402
from skillkit.pipeline import run_sources  # noqa: E402
from skillkit.feeds import build_specs  # noqa: E402
from skillkit.sources import ensure_registry  # noqa: E402

CHECKS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        print(f"FAIL {name}: {detail}")
        sys.exit(1)
    CHECKS.append(name)
    print(f"PASS {name}")


RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><title>Example Tech</title><link>https://example.com/</link>
  <item>
    <title>Rust 1.90 发布</title>
    <link>https://example.com/rust-190</link>
    <description><![CDATA[<p>新的 <b>borrow checker</b> 优化。</p>]]></description>
    <pubDate>Fri, 12 Dec 2026 09:30:00 +0800</pubDate>
    <dc:creator>Alice</dc:creator>
    <guid isPermaLink="false">ex-rust-190</guid>
    <category>rust</category>
  </item>
  <item>
    <title>No link item</title>
  </item>
</channel></rss>"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Blog</title>
  <link href="https://blog.example.org/"/>
  <entry>
    <title>向量检索入门</title>
    <link rel="alternate" href="/posts/vector-search"/>
    <id>tag:blog.example.org,2026:1</id>
    <updated>2026-12-11T20:15:00Z</updated>
    <summary>从倒排到 HNSW。</summary>
    <author><name>Bob</name></author>
    <category term="search"/>
    <category>ml</category>
  </entry>
</feed>"""

RDF = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://purl.org/rss/1.0/">
  <channel><title>RDF Feed</title></channel>
  <item rdf:about="https://old.example.net/a">
    <title>RSS 1.0 条目</title>
    <link>https://old.example.net/a</link>
    <description>legacy</description>
    <dc:date xmlns:dc="http://purl.org/dc/elements/1.1/">2026-12-10T08:00:00Z</dc:date>
  </item>
</rdf:RDF>"""


# ------------------------------------------------------------------ 解析
def test_rss() -> None:
    parsed = parse_feed(RSS, "https://example.com/feed.xml")
    check("C07 RSS 识别", parsed["kind"] == "rss", parsed["kind"])
    check("C07 RSS 频道标题", parsed["title"] == "Example Tech", parsed["title"])
    check("C07 RSS 丢弃无链接条目", len(parsed["items"]) == 1, str(len(parsed["items"])))
    item = parsed["items"][0]
    check("C07 RSS 标题保留中文", item["title"] == "Rust 1.90 发布", item["title"])
    check("C07 RSS HTML 摘要压成纯文本", item["summary"] == "新的 borrow checker 优化。", item["summary"])
    check("C07 RSS 时间归一为 ISO", item["published_at"] == "2026-12-12T01:30:00", str(item["published_at"]))
    check("C07 RSS 作者（dc:creator）", item["author"] == "Alice", str(item["author"]))
    check("C07 RSS guid 作为去重键", item["guid"] == "ex-rust-190", item["guid"])
    check("C07 RSS 标签", "rust" in item["tags"], str(item["tags"]))


def test_atom() -> None:
    parsed = parse_feed(ATOM, "https://blog.example.org/feed.xml")
    check("C08 Atom 识别", parsed["kind"] == "atom", parsed["kind"])
    check("C08 Atom 条目数", len(parsed["items"]) == 1, str(len(parsed["items"])))
    item = parsed["items"][0]
    check("C08 Atom 相对链接转绝对", item["link"] == "https://blog.example.org/posts/vector-search", item["link"])
    check("C08 Atom 时间 UTC 归一", item["published_at"] == "2026-12-11T20:15:00", str(item["published_at"]))
    check("C08 Atom 作者取 name", item["author"] == "Bob", str(item["author"]))
    check("C08 Atom 两种 category 都收", set(item["tags"]) >= {"search", "ml"}, str(item["tags"]))


def test_rdf() -> None:
    parsed = parse_feed(RDF, "https://old.example.net/feed.rdf")
    check("C07 RDF/RSS1.0 识别", parsed["kind"] == "rdf", parsed["kind"])
    check("C07 RDF 条目", len(parsed["items"]) == 1, str(len(parsed["items"])))
    check("C07 RDF dc:date 解析", parsed["items"][0]["published_at"] == "2026-12-10T08:00:00",
          str(parsed["items"][0]["published_at"]))


def test_parse_failures() -> None:
    for bad, label in ((b"not xml at all", "非 XML"), (b"<html><body>hi</body></html>", "HTML 页面")):
        try:
            parse_feed(bad)
        except FeedParseError:
            check(f"C07 {label} 抛 FeedParseError", True)
        else:
            check(f"C07 {label} 抛 FeedParseError", False, "silently returned a feed")


def test_helpers() -> None:
    check("C07 strip_html 去脚本", "evil" not in strip_html("<script>evil()</script>ok"),
          strip_html("<script>evil()</script>ok"))
    check("C07 strip_html 反转义实体", strip_html("a &amp; b") == "a & b", strip_html("a &amp; b"))
    check("C07 normalize_time 非法值返回 None", normalize_time("not a date") is None,
          str(normalize_time("not a date")))


# ------------------------------------------------------------------ 抓取
class FakeResp:
    def __init__(self, status: int, content: bytes = b"", headers: dict | None = None):
        self.status_code = status
        self.content = content
        self.headers = headers or {}
        self.text = content.decode("utf-8", errors="replace")


class FakeClient:
    def __init__(self, resp):
        self.resp = resp
        self.calls = 0

    def get(self, url, *, params=None, headers=None, timeout=None):
        self.calls += 1
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp


def test_fetch_paths() -> None:
    ok = fetch_feed("https://x/feed", client=FakeClient(FakeResp(200, RSS.encode(), {"ETag": '"abc"'})))
    check("C07 条件抓取成功解析", len(ok["items"]) == 1, str(len(ok["items"])))
    check("C07 记录 ETag 供下次增量", ok.get("etag") == '"abc"', str(ok.get("etag")))

    not_modified = fetch_feed("https://x/feed", client=FakeClient(FakeResp(304)))
    check("C07 304 视为未变更", not_modified["not_modified"] is True and not not_modified["items"])

    for status, kind, label in ((429, "rate_limit", "限流"), (401, "auth", "未授权"),
                                (403, "auth", "禁止"), (500, "http", "服务端错误")):
        try:
            fetch_feed("https://x/feed", client=FakeClient(FakeResp(status)))
        except FetchError as exc:
            check(f"C07 HTTP {status}（{label}）分类为 {kind}", exc.kind == kind, f"got {exc.kind}")
        else:
            check(f"C07 HTTP {status}（{label}）分类为 {kind}", False, "no error raised")

    import requests
    try:
        fetch_feed("https://x/feed", client=FakeClient(requests.ConnectionError("down")))
    except FetchError as exc:
        check("C07 网络异常收敛为 network", exc.kind == "network", exc.kind)
    else:
        check("C07 网络异常收敛为 network", False, "no error raised")

    try:
        fetch_feed("https://x/feed", client=FakeClient(FakeResp(200, b"<oops/>")))
    except FetchError as exc:
        check("C07 内容不是 feed 时抛 parse", exc.kind == "parse", exc.kind)
    else:
        check("C07 内容不是 feed 时抛 parse", False, "no error raised")


# ------------------------------------------------------------------ 入库
def test_ingest_and_dedup() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "t.db"
        with IntelDB(str(db_path)) as db:
            client = FakeClient(FakeResp(200, RSS.encode()))
            specs = build_specs([{"id": "ex", "name": "Example", "url": "https://x/feed",
                                  "kind": "rss", "category": "tech"}], client=client, limit_per_feed=10)
            with db.tx() as conn:
                ensure_registry(conn)
                first = run_sources(db, conn, specs)
                second = run_sources(db, conn, specs)
            check("C07 首次入库 1 条", first[0]["inserted"] == 1, str(first[0]))
            check("C07 重复抓取全部去重", second[0]["deduped"] == 1 and second[0]["inserted"] == 0,
                  str(second[0]))
            stats = db.stats()
            check("C07 库内只有 1 条", stats.get("entries") == 1 or stats.get("total") == 1, str(stats))


def test_failure_isolation() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        with IntelDB(str(Path(tmp) / "t.db")) as db:
            good = FakeClient(FakeResp(200, ATOM.encode()))
            specs = build_specs([{"id": "a", "name": "A", "url": "https://a/feed", "kind": "atom", "category": ""}],
                                client=good)
            # 把第一个规格换成会抛错的抓取器
            broken = build_specs([{"id": "b", "name": "B", "url": "https://b/feed", "kind": "rss", "category": ""}],
                                 client=FakeClient(FetchError("boom", kind="network")))
            with db.tx() as conn:
                ensure_registry(conn)
                results = run_sources(db, conn, specs + broken)
            check("C08 好的源照常入库", results[0]["inserted"] == 1, str(results[0]))
            check("C08 坏的源不影响其它源", results[1]["status"] in ("DEGRADED", "OFFLINE"), str(results[1]))
            check("C08 坏源记录了错误", bool(results[1].get("error")), str(results[1]))


# ------------------------------------------------------------------ 配置
def test_config_and_records() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "feeds.yaml"
        cfg.write_text("feeds:\n  - id: a\n    name: A\n    url: https://a/rss\n"
                       "  - id: off\n    name: Off\n    url: https://off/rss\n    enabled: false\n",
                       encoding="utf-8")
        feeds = load_feed_config(cfg)
        check("C07 读取本地 Feed 清单", len(feeds) == 2, str(len(feeds)))
        check("C07 enabled:false 被保留为标记", feeds[1]["enabled"] == "false", str(feeds[1]))
    check("C07 无清单时使用内置公开源", len(load_feed_config(Path("/nonexistent.yaml"))) == len(BUILTIN_FEEDS),
          "builtin fallback")
    check("C07 内置源全部是公开凭据无关", all(f["url"].startswith("https://") for f in BUILTIN_FEEDS))

    records = items_to_records([{"title": "t", "link": "https://x/1", "summary": "s",
                                 "published_at": "2026-01-01T00:00:00", "author": "a",
                                 "guid": "g1", "tags": ["x"]}], "Feed")
    rec = records[0]
    check("C07 Record 保留 external_key 供去重", rec.external_key == "g1", str(rec.external_key))
    check("C07 Record 标记公开通道", rec.extra.get("channel") == "public-rss", json.dumps(rec.extra))


def main() -> int:
    test_rss()
    test_atom()
    test_rdf()
    test_parse_failures()
    test_helpers()
    test_fetch_paths()
    test_ingest_and_dedup()
    test_failure_isolation()
    test_config_and_records()
    print(f"\nPASS test_ksk_feeds: {len(CHECKS)} checks "
          f"(rss/atom/rdf/failure/fetch/ingest/dedup/config)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
