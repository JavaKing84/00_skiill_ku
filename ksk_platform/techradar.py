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
