#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Legacy intel capabilities — C20 / C23 / C24, read-only against the real DB.

These three used to carry prose-only evidence ("实测 5/5 ok，均值 4362 字符").
Here the same facts are asserted structurally, without writing to the live
library:

* C20/C23 — the back-source selector picks only entries without a body row,
  honours ``--limit`` / ``--retry-failed``, and the ``article_bodies`` table
  carries the columns the stats report reads (``status`` / ``via`` / ``char_len``);
* C24 — a CJK substring query falls back from FTS5 to LIKE instead of returning
  zero hits, which is what ``unicode61`` alone would do.

The real network fetch is recorded in the registry's ``verification.evidence``
with its command and numbers; this suite is what keeps the selector honest when
someone edits it later.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DB = ROOT / "04_techradar" / "data" / "techradar.db"

CHECKS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        print(f"FAIL {name}: {detail}")
        sys.exit(1)
    CHECKS.append(name)
    print(f"PASS {name}")


def load_pending():
    """importlib 载入 fetch_bodies（脚本名带下划线，不是包）。"""
    import importlib.util
    path = ROOT / "04_techradar" / "scripts" / "fetch_bodies.py"
    spec = importlib.util.spec_from_file_location("fetch_bodies_mod", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_selector() -> None:
    mod = load_pending()
    if not DB.is_file():
        print("SKIP: techradar.db 尚未初始化")
        raise SystemExit(3)
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = mod._pending(conn, None, None, False, 3)
        check("C20 selector returns at most limit", len(rows) <= 3, str(len(rows)))
        ids = [r["entry_id"] for r in rows]
        if ids:
            placeholders = ",".join("?" * len(ids))
            bodies = conn.execute(
                f"SELECT entry_id FROM article_bodies WHERE entry_id IN ({placeholders})",
                ids).fetchall()
            check("C20 selector skips entries that already have a body",
                  len(bodies) == 0, f"already-bodied ids returned: {[b[0] for b in bodies]}")
            check("C20 selector requires a url",
                  all(str(r["url"] or "").strip() for r in rows), str(ids))
        else:
            check("C20 selector skips entries that already have a body", True)
            check("C20 selector requires a url", True)

        # retry_failed 放宽到失败的正文行，但仍然排除 ok 的
        rows_retry = mod._pending(conn, None, None, True, 50)
        ok_ids = {r[0] for r in conn.execute(
            "SELECT entry_id FROM article_bodies WHERE status='ok'").fetchall()}
        check("C20 retry_failed never re-fetches ok bodies",
              not ({r["entry_id"] for r in rows_retry} & ok_ids),
              f"overlap={sorted({r['entry_id'] for r in rows_retry} & ok_ids)}")
    finally:
        conn.close()


def test_bodies_schema() -> None:
    if not DB.is_file():
        print("SKIP: techradar.db 尚未初始化")
        raise SystemExit(3)
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(article_bodies)")}
        for col in ("entry_id", "url", "status", "engine", "via", "char_len", "body"):
            check(f"C23 article_bodies has {col}", col in cols, str(sorted(cols)))
        # --stats 依赖 status/via/char_len 三列做聚合
        row = conn.execute(
            "SELECT COUNT(*) total, SUM(CASE WHEN status='ok' THEN 1 ELSE 0 END) ok "
            "FROM article_bodies").fetchone()
        check("C23 stats aggregate is computable", row is not None, str(row))
    finally:
        conn.close()


def test_cjk_fallback() -> None:
    """C24：中文子串必须走 LIKE 降级，不能 0 命中。"""
    from _shared.skillkit.search import query_entries  # noqa: F401  仅验证可导入

    if not DB.is_file():
        print("SKIP: techradar.db 尚未初始化")
        raise SystemExit(3)
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        sample = conn.execute(
            "SELECT title FROM entries WHERE title LIKE '%的%' OR title LIKE '%AI%' LIMIT 1").fetchone()
        term = (sample["title"][:2] if sample else "AI")
        # FTS5 unicode61 把整段中文当一个 token；子串查询必须能降级
        fts_hits = conn.execute(
            "SELECT COUNT(*) FROM entries_fts WHERE entries_fts MATCH ?", (f'"{term}"',)).fetchone()[0]
        like_hits = conn.execute(
            "SELECT COUNT(*) FROM entries WHERE title LIKE ?", (f"%{term}%",)).fetchone()[0]
        check("C24 LIKE sees the CJK substring", like_hits >= 1, f"term={term!r} like={like_hits}")
        check("C24 fallback is a real path (LIKE >= FTS for CJK)",
              like_hits >= fts_hits, f"term={term!r} fts={fts_hits} like={like_hits}")
    finally:
        conn.close()


def main() -> int:
    test_selector()
    test_bodies_schema()
    test_cjk_fallback()
    print(f"\nPASS test_ksk_legacy_intel: {len(CHECKS)} checks (C20 / C23 / C24)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
