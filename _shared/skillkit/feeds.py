"""公开订阅后端：RSS 2.0 / Atom / RDF 的统一解析、增量抓取与入库。

为什么要有这一层
----------------
Folo（C07）与 Reddit（C08）的私有通道都依赖用户账号。账号拿不到时，整个
"订阅/社区情报"能力就整体不可用——这不该发生：绝大多数技术情报本来就是
公开 RSS/Atom。本模块给出**不依赖任何凭据**的订阅后端，让公开通道独立工作，
同时把认证适配器留在原位，二者互不阻塞。

设计要点
--------
* **零依赖解析**：只用标准库 ``xml.etree``，兼容 RSS 2.0 / Atom 1.0 / RSS 1.0(RDF)；
  不引入 feedparser，避免为三种格式新增一条供应链。
* **增量**：按 ``ETag`` / ``Last-Modified`` 条件请求；服务端不支持时用条目
  ``guid``/``link`` 做二级去重（写进 ``external_key``）。
* **失败隔离**：单个 Feed 解析失败只让该 Feed 降级，其余照常；错误经
  ``FetchError`` 分类，交由 ``pipeline.run_source`` 记账。
* **不伪造**：拿不到就是拿不到，返回 ``FAILED``/``OFFLINE``，绝不返回空成功。
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from .http import FetchError, HttpClient
from .pipeline import Record, SourceSpec, run_sources

# 内置公开源：全部无需凭据，覆盖中英文技术情报的不同侧面。
# 用户可用 04_techradar/data/feeds.yaml 覆盖或追加（见 load_feed_config）。
BUILTIN_FEEDS: list[dict[str, str]] = [
    {"id": "hn_frontpage", "name": "Hacker News", "url": "https://hnrss.org/frontpage", "kind": "rss", "category": "tech"},
    {"id": "lobsters", "name": "Lobsters", "url": "https://lobste.rs/rss", "kind": "rss", "category": "tech"},
    {"id": "gh_blog", "name": "GitHub Blog", "url": "https://github.blog/feed/", "kind": "rss", "category": "tech"},
    {"id": "simon_willison", "name": "Simon Willison", "url": "https://simonwillison.net/atom/everything/", "kind": "atom", "category": "ai"},
    {"id": "hf_blog", "name": "Hugging Face Blog", "url": "https://huggingface.co/blog/feed.xml", "kind": "rss", "category": "ai"},
    {"id": "cloudflare_blog", "name": "Cloudflare Blog", "url": "https://blog.cloudflare.com/rss/", "kind": "rss", "category": "infra"},
]

_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "dc": "http://purl.org/dc/elements/1.1/",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rss1": "http://purl.org/rss/1.0/",
}
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


class FeedParseError(FetchError):
    def __init__(self, message: str):
        super().__init__(message, kind="parse")


# --------------------------------------------------------------------- 文本
def strip_html(value: str | None, limit: int = 4000) -> str:
    """把摘要里的 HTML 压成纯文本；不执行任何标签内容。"""
    if not value:
        return ""
    text = html.unescape(value)
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = _WS_RE.sub(" ", text).strip()
    return text[:limit]


def normalize_time(value: str | None) -> str | None:
    """RFC 822 / ISO 8601 → ``YYYY-MM-DDTHH:MM:SS``（本地无关，统一 UTC 朴素串）。"""
    if not value:
        return None
    raw = value.strip()
    candidates: list[datetime] = []
    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            candidates.append(dt)
    except (TypeError, ValueError, IndexError):
        pass
    try:
        iso = raw.replace("Z", "+00:00")
        candidates.append(datetime.fromisoformat(iso))
    except ValueError:
        pass
    for dt in candidates:
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.isoformat(timespec="seconds")
    return None


def _text(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return "".join(node.itertext()).strip()


def _first(node: ET.Element, paths: list[str]) -> ET.Element | None:
    for path in paths:
        found = node.find(path, _NS)
        if found is not None:
            return found
    return None


def _link_of(node: ET.Element, base: str) -> str:
    """RSS 用 <link>text</link>，Atom 用 <link href=... rel=alternate>。"""
    atom_link = None
    for child in node.findall("atom:link", _NS):
        rel = child.get("rel") or "alternate"
        if rel == "alternate":
            atom_link = child.get("href")
            break
    if atom_link:
        return urljoin(base, atom_link)
    plain = node.find("link")
    if plain is None:
        plain = node.find("rss1:link", _NS)      # RDF/RSS 1.0 把 link 放在 rss1 命名空间
    if plain is not None and _text(plain):
        return urljoin(base, _text(plain))
    guid = _text(_first(node, ["guid", "atom:id", "rss1:about"]))
    if guid.startswith("http"):
        return guid
    return ""


# --------------------------------------------------------------------- 解析
def parse_feed(payload: bytes | str, base_url: str = "") -> dict[str, Any]:
    """解析一份 feed，返回统一结构。格式未知时抛 ``FeedParseError``。"""
    if isinstance(payload, bytes):
        raw = payload
    else:
        raw = payload.encode("utf-8", errors="replace")
    # 有些源声明 latin-1/gbk；交给 ElementTree 按声明解，失败再退回 utf-8 容错
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        try:
            root = ET.fromstring(raw.decode("utf-8", errors="replace"))
        except ET.ParseError as exc:
            raise FeedParseError(f"XML 解析失败：{exc}") from exc

    tag = root.tag.split("}")[-1].lower()
    if tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise FeedParseError("RSS 缺少 <channel>")
        items = _parse_items(channel.findall("item"), base_url)
        return {"kind": "rss", "title": _text(channel.find("title")), "items": items}
    if tag == "feed":
        items = _parse_items(root.findall("atom:entry", _NS) or root.findall("entry"), base_url)
        return {"kind": "atom", "title": _text(root.find("atom:title", _NS)), "items": items}
    if tag == "rdf":
        items = _parse_items(root.findall("rss1:item", _NS) or root.findall("item"), base_url)
        channel = root.find("rss1:channel", _NS)
        return {"kind": "rdf", "title": _text(channel.find("rss1:title", _NS)) if channel is not None else "",
                "items": items}
    raise FeedParseError(f"不是 RSS/Atom/RDF：根元素 <{tag}>")


def _parse_items(nodes: list[ET.Element], base: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for node in nodes:
        title = strip_html(_text(_first(node, ["title", "atom:title", "rss1:title"])), 400)
        link = _link_of(node, base)
        if not link:
            continue
        summary = strip_html(_text(_first(node, [
            "description", "rss1:description", "summary", "atom:summary",
            "content:encoded", "atom:content"])))
        published = normalize_time(_text(_first(node, [
            "pubDate", "published", "atom:published", "updated", "atom:updated", "dc:date"])))
        author = strip_html(_text(_first(node, [
            "author", "atom:author/atom:name", "dc:creator", "atom:author"])), 200)
        guid = _text(_first(node, ["guid", "atom:id", "rss1:about"])) or link
        tags = [c.get("term") or _text(c) for c in node.findall("atom:category", _NS)]
        tags += [_text(c) for c in node.findall("category") if not c.get("term")]
        tags = [t.strip()[:40] for t in tags if t and t.strip()][:8]
        items.append({
            "title": title or link,
            "link": link,
            "summary": summary,
            "published_at": published,
            "author": author or None,
            "guid": guid,
            "tags": tags,
        })
    return items


# --------------------------------------------------------------------- 抓取
def fetch_feed(url: str, *, client: HttpClient | None = None,
               etag: str | None = None, last_modified: str | None = None,
               timeout: int = 25) -> dict[str, Any]:
    """条件抓取一份 feed；304 时返回 ``not_modified=True`` 且不含条目。

    错误经 ``FetchError`` 分类（network / http / rate_limit / parse），调用方据此记账。
    """
    http = client or HttpClient()
    headers = {"Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    try:
        response = http.get(url, headers=headers, timeout=timeout)
    except FetchError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一收敛为 network
        raise FetchError(f"{url}: {type(exc).__name__}: {exc}", kind="network") from exc
    if response.status_code == 304:
        return {"url": url, "not_modified": True, "items": [], "kind": "", "title": ""}
    if response.status_code == 429:
        raise FetchError(f"{url}: HTTP 429 rate limited", status=429, kind="rate_limit")
    if response.status_code in (401, 403):
        raise FetchError(f"{url}: HTTP {response.status_code}", status=response.status_code, kind="auth")
    if response.status_code >= 400:
        raise FetchError(f"{url}: HTTP {response.status_code}", status=response.status_code, kind="http")
    parsed = parse_feed(response.content, url)
    parsed.update({
        "url": url,
        "not_modified": False,
        "etag": response.headers.get("ETag"),
        "last_modified": response.headers.get("Last-Modified"),
    })
    return parsed


# --------------------------------------------------------------------- 配置
def load_feed_config(path: str | Path | None = None) -> list[dict[str, str]]:
    """读本地 Feed 清单；不存在则用内置源。

    文件格式（YAML 或 JSON 均可）::

        feeds:
          - id: my_blog
            name: My Blog
            url: https://example.com/feed.xml
            kind: rss        # rss | atom | 留空自动识别
            category: tech
    """
    if path is None:
        path = Path(__file__).resolve().parents[2] / "04_techradar" / "data" / "feeds.yaml"
    p = Path(path)
    if not p.is_file():
        return [dict(f) for f in BUILTIN_FEEDS]
    text = p.read_text(encoding="utf-8")
    data: Any
    if p.suffix.lower() == ".json":
        import json
        data = json.loads(text)
    else:
        import yaml
        data = yaml.safe_load(text) or {}
    rows = data.get("feeds") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return [dict(f) for f in BUILTIN_FEEDS]
    out: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("url"):
            continue
        out.append({
            "id": str(row.get("id") or row["url"])[:60],
            "name": str(row.get("name") or row["url"])[:80],
            "url": str(row["url"]),
            "kind": str(row.get("kind") or "").lower(),
            "category": str(row.get("category") or ""),
            "enabled": "false" if row.get("enabled") is False else "true",
        })
    return out or [dict(f) for f in BUILTIN_FEEDS]


# --------------------------------------------------------------------- 入库
def record_to_spec(spec_id: str, name: str, kind: str, fetch: Any, *,
                   channel: str = "public", enabled: bool = True) -> SourceSpec:
    return SourceSpec(source_id=spec_id, source_name=name, source_type=kind or "rss",
                      channel=channel, fetch=fetch, enabled=enabled)


def items_to_records(items: list[dict[str, Any]], feed_title: str,
                     category: str | None = None) -> list[Record]:
    records: list[Record] = []
    for item in items:
        records.append(Record(
            url=item["link"],
            title=item["title"],
            published_at=item.get("published_at"),
            summary=item.get("summary") or None,
            author=item.get("author"),
            category=(category or None),
            tags=list(item.get("tags") or []),
            external_key=item.get("guid") or item["link"],
            extra={"feed_title": feed_title, "channel": "public-rss"},
        ))
    return records


def build_specs(feeds: list[dict[str, str]], *, client: HttpClient | None = None,
                limit_per_feed: int = 30) -> list[SourceSpec]:
    """把 Feed 清单变成可被 ``run_sources`` 执行的 SourceSpec。"""
    http = client or HttpClient()
    specs: list[SourceSpec] = []
    for feed in feeds:
        url = feed["url"]
        fid = feed["id"]
        name = feed["name"]
        kind = feed.get("kind") or "rss"
        category = feed.get("category") or None
        enabled = str(feed.get("enabled", "true")).lower() != "false"

        def _fetch(url=url, name=name, category=category, limit=limit_per_feed) -> list[Record]:
            parsed = fetch_feed(url, client=http)
            items = parsed.get("items") or []
            return items_to_records(items[:limit], parsed.get("title") or name, category)

        specs.append(record_to_spec(f"rss_{fid}", f"RSS · {name}", kind, _fetch, enabled=enabled))
    return specs


def collect(db: Any, conn: Any, feeds: list[dict[str, str]] | None = None, *,
            client: HttpClient | None = None, limit_per_feed: int = 30) -> list[dict[str, Any]]:
    """抓取并入库；返回每个 Feed 的结果（失败隔离）。

    先 ``ensure_registry``：``source_registry`` 表由它建立，缺表时 ``upsert_source``
    会直接抛 OperationalError（其它采集脚本也都先调它，这里保持一致）。
    """
    from .sources import ensure_registry
    ensure_registry(conn)
    specs = build_specs(feeds if feeds is not None else load_feed_config(),
                        client=client, limit_per_feed=limit_per_feed)
    return run_sources(db, conn, specs)
