"""TechRadar runtime bridge.

The collection scripts and SQLite schema already exist under ``04_techradar``.
This module adds two executable capabilities so the agent no longer depends on
a pre-existing database file:

* ``techradar.init_db`` — create/migrate the schema with ``skillkit.inteldb``
  and report a real ``PRAGMA integrity_check``.
* ``techradar.ingest`` — persist one real entry (URL/title/summary) and return
  the inserted/duplicate verdict plus the row id.

No fabricated rows: the caller must supply a real source URL.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .config import ROOT

DEFAULT_DB = Path(os.environ.get(
    "KSK_TECHRADAR_DB", ROOT / "04_techradar" / "data" / "techradar.db"))


def _inteldb():
    shared = str(ROOT / "_shared")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    from skillkit.inteldb import IntelDB  # noqa: WPS433
    return IntelDB


def _resolve_db(input_data: dict) -> Path:
    return Path(str(input_data.get("db") or DEFAULT_DB)).expanduser()


def init_db_cap(input_data: dict, ctx) -> dict:
    db = _resolve_db(input_data)
    created = not db.exists()
    IntelDB = _inteldb()
    with IntelDB(db) as store:
        entries = store.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        integrity = store.conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [row[0] for row in store.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    report = {"schema": "techradar-db-v1", "db": str(db), "created": created,
              "entries": int(entries), "integrity": integrity,
              "tables": tables, "ok": integrity == "ok"}
    out = ctx.output_dir("techradar")
    (out / "db_status.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(out / "db_status.json")
    return report


def ingest_cap(input_data: dict, ctx) -> dict:
    url = str(input_data.get("url") or "").strip()
    title = str(input_data.get("title") or "").strip()
    if not url:
        raise ValueError("techradar.ingest needs a real source url")
    if not title:
        raise ValueError("techradar.ingest needs a title")
    db = _resolve_db(input_data)
    IntelDB = _inteldb()
    with IntelDB(db) as store:
        result = store.add_entry(
            source_name=str(input_data.get("source") or "manual"),
            source_kind=str(input_data.get("kind") or "web"),
            url=url,
            title=title,
            author=input_data.get("author"),
            published_at=input_data.get("published_at"),
            summary=input_data.get("summary"),
            tags=list(input_data.get("tags") or []),
        )
        row = store.conn.execute(
            "SELECT entry_id FROM entries WHERE content_hash IS NOT NULL AND url=? "
            "ORDER BY entry_id DESC LIMIT 1", (url,)).fetchone()
        total = store.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    report = {"schema": "techradar-ingest-v1", "db": str(db), "url": url,
              "result": result, "entry_id": int(row[0]) if row else None,
              "entries": int(total)}
    out = ctx.output_dir("techradar")
    (out / "ingest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(out / "ingest.json")
    return report


def collect_github_cap(input_data: dict, ctx) -> dict:
    """Collect real public GitHub repositories through the Search API.

    ``base_url`` exists for tests with a local HTTP server; production uses
    ``https://api.github.com``. The token, if present, is read from the
    environment and never written to reports.
    """
    query = str(input_data.get("query") or "agent").strip()
    limit = max(1, min(int(input_data.get("limit") or 10), 30))
    base = str(input_data.get("base_url") or "https://api.github.com").rstrip("/")
    api = (f"{base}/search/repositories?q={urllib.parse.quote(query)}"
           f"&sort=stars&order=desc&per_page={limit}")
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "ksk-techradar"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(api, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"GitHub API HTTP {exc.code} for {api}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"GitHub API unreachable: {exc.reason}") from exc

    items = payload.get("items") or []
    db = _resolve_db(input_data)
    IntelDB = _inteldb()
    inserted = duplicates = 0
    with IntelDB(db) as store:
        for item in items[:limit]:
            html_url = str(item.get("html_url") or "")
            full_name = str(item.get("full_name") or "")
            if not html_url or not full_name:
                continue
            result = store.add_entry(
                source_name="github", source_kind="github",
                url=html_url, title=full_name,
                summary=(item.get("description") or "")[:500],
                published_at=item.get("updated_at"),
                metrics={"stars": item.get("stargazers_count"),
                         "forks": item.get("forks_count")},
                extra={"language": item.get("language"),
                       "topics": item.get("topics") or []},
                tags=list(item.get("topics") or [])[:8],
            )
            inserted += result == "inserted"
            duplicates += result == "duplicate"
        total = store.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]

    report = {"schema": "techradar-collect-github-v1", "query": query,
              "api": api, "fetched": len(items), "inserted": inserted,
              "duplicates": duplicates, "entries": int(total), "db": str(db)}
    out = ctx.output_dir("techradar")
    path = out / "collect_github.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(path)
    return report
