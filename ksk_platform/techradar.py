"""TechRadar runtime bridge: database lifecycle + source collectors.

Executable capabilities:

* ``techradar.init_db`` — create/migrate the schema, return real integrity facts
* ``techradar.ingest`` — persist one real URL/title entry
* ``techradar.collect_github`` / ``collect_github_issues`` / ``collect_reddit``
  / ``collect_stackoverflow`` / ``collect_folo`` — normalized source adapters

Database files stay local (``*.db`` is ignored).  Credentials are read from the
environment only and never echoed into reports.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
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


def resolve_db(db: str | Path | None = None) -> Path:
    return Path(str(db or DEFAULT_DB)).expanduser()


def _resolve_db(input_data: dict) -> Path:
    return resolve_db(input_data.get("db"))


def db_status(db: str | Path | None = None, *, create: bool = False) -> dict:
    """Inspect or initialize the real SQLite database."""
    path = resolve_db(db)
    existed = path.exists()
    if not path.exists() and not create:
        return {"schema": "techradar-db-v1", "db": str(path), "exists": False,
                "created": False, "entries": 0, "integrity": "missing",
                "tables": [], "schema_version": "", "bytes": 0, "ok": False,
                "error": "database file does not exist"}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        IntelDB = _inteldb()
        with IntelDB(path) as store:
            if create:
                shared = str(ROOT / "_shared")
                if shared not in sys.path:
                    sys.path.insert(0, shared)
                from skillkit.sources import ensure_registry  # noqa: WPS433
                ensure_registry(store.conn)
                from .techradar_collectors import seed_public_sources  # noqa: WPS433
                seed_public_sources(store.conn)
            entries = int(store.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
            integrity = str(store.conn.execute("PRAGMA integrity_check").fetchone()[0])
            tables = [row[0] for row in store.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            version = ""
            if "schema_meta" in tables:
                row = store.conn.execute(
                    "SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
                version = row[0] if row else ""
    except (sqlite3.OperationalError, OSError) as exc:
        raise RuntimeError(f"DB_UNWRITABLE: {path}: {exc}") from exc
    except sqlite3.DatabaseError as exc:
        raise RuntimeError(f"DB_CORRUPT: {path}: {exc}") from exc
    return {"schema": "techradar-db-v1", "db": str(path), "exists": path.exists(),
            "created": create and not existed, "entries": entries,
            "integrity": integrity, "tables": tables, "schema_version": version,
            "bytes": path.stat().st_size if path.exists() else 0,
            "ok": integrity == "ok" and path.exists()}


def _write_report(ctx, filename: str, report: dict) -> dict:
    out = ctx.output_dir("techradar")
    path = out / filename
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(path)
    return report


def init_db_cap(input_data: dict, ctx) -> dict:
    report = db_status(input_data.get("db"), create=True)
    return _write_report(ctx, "db_status.json", report)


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
            url=url, title=title,
            author=input_data.get("author"),
            published_at=input_data.get("published_at"),
            summary=input_data.get("summary"),
            tags=list(input_data.get("tags") or []),
        )
        row = store.conn.execute(
            "SELECT entry_id FROM entries WHERE url=? ORDER BY entry_id DESC LIMIT 1",
            (url,)).fetchone()
        total = store.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    report = {"schema": "techradar-ingest-v1", "db": str(db), "url": url,
              "result": result, "entry_id": int(row[0]) if row else None,
              "entries": int(total)}
    return _write_report(ctx, "ingest.json", report)


def _collect_cap(kind: str, input_data: dict, ctx) -> dict:
    from . import techradar_collectors as tc

    db = _resolve_db(input_data)
    other = {k: v for k, v in input_data.items() if k not in {"db", "query", "limit"}}
    collectors = {
        "github": lambda: tc.collect_github(
            str(input_data.get("query") or "agent"),
            int(input_data.get("limit") or 10), db,
            base_url=str(input_data.get("base_url") or "https://api.github.com")),
        "github_issues": lambda: tc.collect_github_issues(
            str(input_data.get("query") or "error"),
            int(input_data.get("limit") or 10), db,
            base_url=str(input_data.get("base_url") or "https://api.github.com")),
        "stackoverflow": lambda: tc.collect_stackoverflow(
            list(input_data.get("tags") or ["python"]),
            int(input_data.get("limit") or 10), db,
            base_url=str(input_data.get("base_url") or "https://api.stackexchange.com")),
        "reddit": lambda: tc.collect_reddit(
            str(input_data.get("subreddit") or "Python"),
            int(input_data.get("limit") or 10), db,
            base_url=str(input_data.get("base_url") or "https://oauth.reddit.com"),
            token_url=str(input_data.get("token_url")
                          or "https://www.reddit.com/api/v1/access_token")),
        "folo": lambda: tc.collect_folo(
            int(input_data.get("limit") or 10), db,
            base_url=str(input_data.get("base_url") or "https://api.follow.is"),
            max_feeds=int(input_data.get("max_feeds") or 5)),
    }
    report = collectors[kind]().as_dict()
    report.update({"schema": f"techradar-collect-{kind}-v1", "params": other})
    return _write_report(ctx, f"collect_{kind}.json", report)


def collect_github_cap(input_data: dict, ctx) -> dict:
    return _collect_cap("github", input_data, ctx)


def collect_github_issues_cap(input_data: dict, ctx) -> dict:
    return _collect_cap("github_issues", input_data, ctx)


def collect_stackoverflow_cap(input_data: dict, ctx) -> dict:
    return _collect_cap("stackoverflow", input_data, ctx)


def collect_reddit_cap(input_data: dict, ctx) -> dict:
    return _collect_cap("reddit", input_data, ctx)


def collect_folo_cap(input_data: dict, ctx) -> dict:
    return _collect_cap("folo", input_data, ctx)


def search_cap(input_data: dict, ctx) -> dict:
    """Query the real local intelligence database (FTS5 with LIKE fallback)."""
    import sqlite3

    from .executor import CapabilityBlocked

    db = _resolve_db(input_data)
    status = db_status(db)
    if not status["exists"]:
        raise CapabilityBlocked(f"DB_MISSING: {db}; run `ksk techradar init` first")
    if not status["ok"]:
        raise RuntimeError(f"DB_BROKEN: {db}; integrity={status['integrity']}")
    shared = str(ROOT / "_shared")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    from skillkit import search as sx  # noqa: WPS433
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        result = sx.query_entries(
            conn,
            text=str(input_data.get("text") or "") or None,
            since=input_data.get("since") or None,
            until=input_data.get("until") or None,
            tags=list(input_data.get("tags") or []) or None,
            sources=list(input_data.get("sources") or []) or None,
            related_to=input_data.get("related_to"),
            limit=max(1, min(int(input_data.get("limit") or 10), 100)),
            engine=str(input_data.get("engine") or "auto"),
            order=str(input_data.get("order") or "published_desc"),
        )
    finally:
        conn.close()
    report = {"schema": "techradar-search-v1", "db": str(db), **result}
    report["note"] = "零命中：本地库没有匹配条目" if not result.get("rows") else ""
    return _write_report(ctx, "search.json", report)
