"""TechRadar source adapters with one normalized record shape.

Every adapter returns::

    {source, ok, fetched, inserted, duplicates, entries, items, db, auth, api}

``items`` are normalized to ``url/title/summary/author/published_at/tags/
metadata`` before being persisted through ``skillkit.inteldb.IntelDB``.

Credential handling: tokens are read from the environment only, never written
to reports. Missing credentials raise ``CollectorError("CREDENTIAL_MISSING")``
so callers can mark the task BLOCKED instead of faking a successful collection.
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import unescape
from pathlib import Path


class CollectorError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass
class CollectResult:
    source: str
    db: str
    fetched: int = 0
    inserted: int = 0
    duplicates: int = 0
    entries: int = 0
    auth: str = "anonymous"
    api: str = ""
    items: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        payload = dict(self.__dict__)
        payload["ok"] = True
        payload["top_url"] = self.items[0]["url"] if self.items else ""
        payload["top_title"] = self.items[0]["title"] if self.items else ""
        return payload


def _request_json(url: str, *, headers: dict | None = None, data: bytes | None = None,
                  method: str = "GET", timeout: float = 30) -> tuple[dict | list, str]:
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return json.loads(raw), url
    except urllib.error.HTTPError as exc:
        body = (exc.read() or b"").decode("utf-8", errors="replace")[:300]
        if exc.code in (401, 403):
            raise CollectorError("AUTH_FAILED", f"HTTP {exc.code} from {url}: {body}") from exc
        if exc.code == 429:
            raise CollectorError("RATE_LIMITED", f"HTTP 429 from {url}: {body}") from exc
        raise CollectorError("HTTP_ERROR", f"HTTP {exc.code} from {url}: {body}") from exc
    except urllib.error.URLError as exc:
        raise CollectorError("NETWORK_ERROR", f"{exc.reason} ({url})") from exc
    except json.JSONDecodeError as exc:
        raise CollectorError("BAD_RESPONSE", f"invalid JSON from {url}: {exc}") from exc


def _clean_text(raw: str | None, limit: int = 600) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", unescape(text)).strip()[:limit]


def _iso(value) -> str:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat(timespec="seconds")
    return str(value or "")


def seed_public_sources(conn) -> int:
    """Register every public source (no network) so the registry is complete."""
    import sys as _sys
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[1]
    for rel in (root / "_shared", root / "04_techradar" / "scripts"):
        if str(rel) not in _sys.path:
            _sys.path.insert(0, str(rel))
    from skillkit.http import HttpClient
    from skillkit.policy import CrawlPolicy
    from skillkit.sources import ensure_registry, upsert_source
    from public_sources import build_specs

    ensure_registry(conn)
    client = HttpClient(CrawlPolicy(timeout_seconds=10, max_retries=0,
                                    min_interval_seconds=0))
    specs = build_specs(client, limit=5)
    for spec in specs:
        upsert_source(
            conn, spec.source_id, spec.source_name, spec.source_type, "public",
            auth_required=False, authorization_status="not_required",
            credential_status="not_required", status="READY",
            implementation_status="IMPLEMENTED", configuration_status="CONFIGURED")
    return len(specs)


def _persist(db: str | Path, source: str, kind: str, items: list[dict]) -> CollectResult:
    from .techradar import _inteldb  # local import avoids a module cycle

    result = CollectResult(source=source, db=str(db))
    IntelDB = _inteldb()
    with IntelDB(db) as store:
        for item in items:
            url = str(item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            if not url or not title:
                continue
            verdict = store.add_entry(
                source_name=source, source_kind=kind, url=url, title=title,
                author=item.get("author"), published_at=item.get("published_at"),
                summary=item.get("summary"),
                metrics=item.get("metrics") or {},
                extra=item.get("metadata") or {},
                tags=list(item.get("tags") or [])[:8],
                origin_source=source,
            )
            result.fetched += 1
            result.inserted += verdict == "inserted"
            result.duplicates += verdict == "duplicate"
        result.entries = int(store.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
    result.items = [{"url": i.get("url"), "title": i.get("title")} for i in items[:10]]
    return result


def collect_github(query: str, limit: int, db: str | Path, *,
                   base_url: str = "https://api.github.com") -> CollectResult:
    base = base_url.rstrip("/")
    api = (f"{base}/search/repositories?q={urllib.parse.quote(query)}"
           f"&sort=stars&order=desc&per_page={max(1, min(limit, 30))}")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ksk-techradar"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    auth = "anonymous"
    if token:
        headers["Authorization"] = f"Bearer {token}"
        auth = "token"
    payload, _ = _request_json(api, headers=headers)
    items = []
    for repo in (payload.get("items") or [])[:limit]:
        items.append({
            "url": repo.get("html_url"), "title": repo.get("full_name"),
            "summary": _clean_text(repo.get("description")),
            "author": (repo.get("owner") or {}).get("login"),
            "published_at": _iso(repo.get("updated_at")),
            "tags": repo.get("topics") or [],
            "metrics": {"stars": repo.get("stargazers_count"),
                        "forks": repo.get("forks_count")},
            "metadata": {"language": repo.get("language")},
        })
    result = _persist(db, "github", "github", items)
    result.auth, result.api = auth, api
    return result


def collect_github_issues(query: str, limit: int, db: str | Path, *,
                          base_url: str = "https://api.github.com") -> CollectResult:
    base = base_url.rstrip("/")
    query = query if "is:" in query else f"{query} is:issue"
    api = (f"{base}/search/issues?q={urllib.parse.quote(query)}"
           f"&sort=updated&order=desc&per_page={max(1, min(limit, 30))}")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ksk-techradar"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    auth = "anonymous"
    if token:
        headers["Authorization"] = f"Bearer {token}"
        auth = "token"
    payload, _ = _request_json(api, headers=headers)
    items = []
    for issue in (payload.get("items") or [])[:limit]:
        items.append({
            "url": issue.get("html_url"), "title": issue.get("title"),
            "summary": _clean_text(issue.get("body")),
            "author": (issue.get("user") or {}).get("login"),
            "published_at": _iso(issue.get("created_at")),
            "tags": [label.get("name") for label in (issue.get("labels") or [])
                     if label.get("name")],
            "metrics": {"comments": issue.get("comments")},
            "metadata": {"state": issue.get("state"), "repo": issue.get("repository_url")},
        })
    result = _persist(db, "github_issues", "github", items)
    result.auth, result.api = auth, api
    return result


def collect_stackoverflow(tags: list[str], limit: int, db: str | Path, *,
                          base_url: str = "https://api.stackexchange.com") -> CollectResult:
    base = base_url.rstrip("/")
    params = urllib.parse.urlencode({
        "site": "stackoverflow", "tagged": ";".join(tags),
        "pagesize": max(1, min(limit, 30)), "order": "desc", "sort": "activity",
    })
    api = f"{base}/2.3/questions?{params}"
    payload, _ = _request_json(api, headers={"User-Agent": "ksk-techradar"})
    items = []
    for question in (payload.get("items") or [])[:limit]:
        items.append({
            "url": question.get("link"), "title": question.get("title"),
            "summary": _clean_text(question.get("body")),
            "author": (question.get("owner") or {}).get("display_name"),
            "published_at": _iso(question.get("creation_date")),
            "tags": question.get("tags") or [],
            "metrics": {"score": question.get("score"),
                        "answers": question.get("answer_count")},
            "metadata": {"is_answered": question.get("is_answered")},
        })
    result = _persist(db, "stackoverflow", "stackoverflow", items)
    result.api = api
    return result


def collect_reddit(subreddit: str, limit: int, db: str | Path, *,
                   base_url: str = "https://oauth.reddit.com",
                   token_url: str = "https://www.reddit.com/api/v1/access_token",
                   timeout: float = 30) -> CollectResult:
    client_id = os.environ.get("REDDIT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("REDDIT_CLIENT_SECRET", "").strip()
    user_agent = os.environ.get("REDDIT_USER_AGENT", "ksk-techradar/2.5").strip()
    if not client_id or not client_secret:
        raise CollectorError(
            "CREDENTIAL_MISSING",
            "需要 REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET（Reddit Data API OAuth）")
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    body = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode()
    token_payload, _ = _request_json(
        token_url, method="POST", data=body, timeout=timeout,
        headers={"Authorization": f"Basic {basic}",
                 "Content-Type": "application/x-www-form-urlencoded",
                 "User-Agent": user_agent})
    token = token_payload.get("access_token")
    if not token:
        raise CollectorError("AUTH_FAILED", "Reddit 未返回 access_token")
    api = f"{base_url.rstrip('/')}/r/{urllib.parse.quote(subreddit)}/new?limit={max(1, min(limit, 100))}"
    payload, _ = _request_json(api, timeout=timeout,
                               headers={"Authorization": f"Bearer {token}",
                                        "User-Agent": user_agent})
    children = ((payload.get("data") or {}).get("children") or [])
    items = []
    for child in children[:limit]:
        post = child.get("data") or {}
        permalink = post.get("permalink") or ""
        items.append({
            "url": f"https://www.reddit.com{permalink}" if permalink else post.get("url"),
            "title": post.get("title"),
            "summary": _clean_text(post.get("selftext")),
            "author": post.get("author"),
            "published_at": _iso(post.get("created_utc")),
            "tags": [post.get("link_flair_text")] if post.get("link_flair_text") else [],
            "metrics": {"score": post.get("score"), "comments": post.get("num_comments")},
            "metadata": {"subreddit": post.get("subreddit")},
        })
    result = _persist(db, "reddit", "reddit", items)
    result.auth, result.api = "oauth", api
    return result


def _envelope(payload: dict | list) -> dict | list:
    if isinstance(payload, dict) and "code" in payload and payload.get("code") != 0:
        raise CollectorError("API_ERROR", str(payload.get("message") or payload.get("code")))
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def collect_folo(limit: int, db: str | Path, *, base_url: str = "https://api.follow.is",
                 max_feeds: int = 5, timeout: float = 30) -> CollectResult:
    token = os.environ.get("FOLO_SESSION_TOKEN", "").strip()
    if not token:
        raise CollectorError(
            "CREDENTIAL_MISSING",
            "需要 FOLO_SESSION_TOKEN（Folo 浏览器会话 Cookie）")
    base = base_url.rstrip("/")
    headers = {"Cookie": f"__Secure-better-auth.session_token={token}",
               "User-Agent": os.environ.get("FOLO_USER_AGENT", "Mozilla/5.0 (ksk-techradar)"),
               "Accept": "application/json"}
    subs_payload, _ = _request_json(f"{base}/subscriptions?view=0", headers=headers,
                                    timeout=timeout)
    subs = _envelope(subs_payload)
    feeds = subs if isinstance(subs, list) else (subs.get("feeds") or subs.get("subscriptions") or [])
    items: list[dict] = []
    for feed in feeds[:max_feeds]:
        feed_id = str(feed.get("id") or feed.get("feedId") or "")
        if not feed_id:
            continue
        body = json.dumps({"view": 0, "feedId": feed_id, "limit": limit,
                           "withContent": True}).encode()
        payload, _ = _request_json(f"{base}/entries", method="POST", data=body,
                                   headers={**headers, "Content-Type": "application/json"},
                                   timeout=timeout)
        data = _envelope(payload)
        entries = data if isinstance(data, list) else (data.get("entries") or data.get("items") or [])
        for entry in entries[:limit]:
            items.append({
                "url": entry.get("url") or entry.get("link"),
                "title": entry.get("title"),
                "summary": _clean_text(entry.get("content") or entry.get("description")),
                "author": entry.get("author"),
                "published_at": _iso(entry.get("publishedAt") or entry.get("published_at")),
                "tags": [feed.get("title")] if feed.get("title") else [],
                "metrics": {},
                "metadata": {"feed_id": feed_id},
            })
    result = _persist(db, "folo", "folo", items)
    result.auth, result.api = "cookie", base
    return result
