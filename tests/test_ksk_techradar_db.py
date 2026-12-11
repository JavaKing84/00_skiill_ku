#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TechRadar SQLite lifecycle: init/idempotency/ingest/dedupe/migration/errors/CLI."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.techradar import DEFAULT_DB, db_status, ingest_cap  # noqa: E402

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
        self.workflow_id = "wf_db"
        self.task_id = "t"

    def output_dir(self, name: str) -> Path:
        path = self.workspace / name
        path.mkdir(parents=True, exist_ok=True)
        return path


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        db = ws / "techradar.db"
        missing = db_status(db)
        check(not missing["exists"] and missing["integrity"] == "missing",
              "missing database is reported, not auto-created by check")
        init = db_status(db, create=True)
        check(init["created"] and init["ok"] and init["integrity"] == "ok",
              f"first init creates schema ({init['integrity']})")
        check("entries" in init["tables"] and init["schema_version"],
              f"schema version recorded ({init['schema_version']}, {len(init['tables'])} tables)")

        again = db_status(db, create=True)
        check(not again["created"] and again["ok"],
              "repeated init is idempotent")

        first = ingest_cap({"db": str(db), "url": "https://example.com/a",
                            "title": "Entry A", "summary": "s"}, Ctx(ws / "i1"))
        check(first["result"] == "inserted" and first["entry_id"], "entry inserted")
        dup = ingest_cap({"db": str(db), "url": "https://example.com/a",
                          "title": "Entry A", "summary": "s"}, Ctx(ws / "i2"))
        check(dup["result"] == "duplicate" and dup["entries"] == 1,
              "duplicate entry is rejected by content hash")
        check(Path(first["report_path"]).exists(), "ingest report written")

        reopened = db_status(db)
        check(reopened["entries"] == 1 and reopened["integrity"] == "ok",
              "database survives process/store reopen")

        # v1-style database: migrations add v2+ columns without losing rows
        legacy = ws / "legacy.db"
        conn = sqlite3.connect(legacy)
        conn.executescript("""
        CREATE TABLE sources (source_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL,
                              kind TEXT NOT NULL, base_url TEXT, auth_state TEXT DEFAULT 'unknown', note TEXT);
        CREATE TABLE entries (entry_id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER,
                              url TEXT NOT NULL, title TEXT, author TEXT, published_at TEXT,
                              collected_at TEXT NOT NULL, summary TEXT, content_hash TEXT NOT NULL UNIQUE,
                              read_state TEXT DEFAULT 'title_scanned', metrics_json TEXT, extra_json TEXT);
        """)
        conn.execute("INSERT INTO entries(url,title,collected_at,content_hash) "
                     "VALUES('https://legacy.test/x','Legacy','2026-01-01','legacyhash')")
        conn.commit()
        conn.close()
        migrated = db_status(legacy, create=True)
        conn = sqlite3.connect(legacy)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(entries)")}
        rows = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        conn.close()
        check(migrated["ok"] and rows == 1 and {"canonical_key", "first_seen_at", "link_status"} <= cols,
              f"v1 schema migrated without data loss ({len(cols)} columns, {rows} row)")

        bad = ws / "corrupt.db"
        bad.write_bytes(b"this is not sqlite")
        try:
            db_status(bad, create=True)
            check(False, "corrupt database must raise")
        except RuntimeError as exc:
            check(str(exc).startswith("DB_"), f"corrupt database classified ({exc})")

        try:
            db_status("/proc/ksk_no_such_dir/x.db", create=True)
            check(False, "unwritable path must raise")
        except RuntimeError as exc:
            check(str(exc).startswith("DB_"), f"unwritable path classified ({exc})")

        cli = subprocess.run(
            [sys.executable, "-m", "ksk_platform.cli", "techradar", "stats", "--db", str(db)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120)
        payload = json.loads(cli.stdout) if cli.returncode == 0 else {}
        check(cli.returncode == 0 and payload.get("entries") == 1,
              f"ksk techradar stats reports the real row (exit={cli.returncode})")

    check(str(DEFAULT_DB).endswith("04_techradar/data/techradar.db"),
          f"default DB path is stable ({DEFAULT_DB})")
    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for item in failures:
            print("  -", item)
        return 2
    print(f"\nPASS test_ksk_techradar_db: {checks} checks "
          "(init/idempotency/ingest/dedupe/migration/errors/CLI)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
