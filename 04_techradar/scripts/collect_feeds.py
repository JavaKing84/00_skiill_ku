#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""collect_feeds.py — 通道 A-extra：公开订阅（RSS / Atom / RDF）采集。

与通道 B（Folo / Reddit 认证接入）的关系
---------------------------------------
这两条通道**互不依赖**。认证凭据拿不到时，本脚本照常把公开订阅的条目采进同一个
``entries`` 表，FTS / 时间 / 标签检索全部可用。它不声称能读用户的私有订阅——
入库记录的 ``extra.channel = "public-rss"`` 就是这个边界。

用法
----
    # 用内置公开源（无需任何凭据）
    python 04_techradar/scripts/collect_feeds.py --db 04_techradar/data/techradar.db --init

    # 用本地清单（04_techradar/data/feeds.yaml，格式见 skillkit.feeds.load_feed_config）
    python 04_techradar/scripts/collect_feeds.py --db ... --config my_feeds.yaml

    # 临时指定一个 Feed，只抓不入库
    python 04_techradar/scripts/collect_feeds.py --db ... --feed https://example.com/rss --dry-run

失败隔离：任一个 Feed 解析/网络失败只让它自己降级，其余照常入库，退出码仍为 0；
``--strict`` 时只要有 Feed 失败就返回 1（供 CI 用）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "_shared"))

from skillkit.feeds import collect, fetch_feed, load_feed_config  # noqa: E402
from skillkit.http import HttpClient  # noqa: E402
from skillkit.inteldb import IntelDB  # noqa: E402
from skillkit.policy import CrawlPolicy  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "04_techradar" / "data" / "techradar.db"))
    ap.add_argument("--init", action="store_true", help="仅初始化/迁移库后退出")
    ap.add_argument("--config", default=None, help="Feed 清单 yaml/json；默认内置公开源")
    ap.add_argument("--feed", action="append", default=[], help="临时追加一个 Feed URL（可重复）")
    ap.add_argument("--limit", type=int, default=30, help="每个 Feed 最多入库条数")
    ap.add_argument("--dry-run", action="store_true", help="只抓取与解析，不写库")
    ap.add_argument("--strict", action="store_true", help="有 Feed 失败即非零退出")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = ap.parse_args()

    # HttpClient 默认 trust_env=False（跨机器结果一致）；需要代理的源显式用 SKILLKIT_PROXY，
    # 与 01_crawler / public_sources 的约定一致。
    proxy = (os.environ.get("SKILLKIT_PROXY") or os.environ.get("HTTPS_PROXY")
             or os.environ.get("https_proxy") or "").strip() or None
    client = HttpClient(CrawlPolicy(timeout_seconds=25, max_retries=2,
                                    backoff_base_seconds=1.5, min_interval_seconds=0.5),
                        proxy=proxy)

    if args.dry_run:
        urls = list(args.feed)
        if not urls:
            urls = [f["url"] for f in load_feed_config(args.config)]
        rows = []
        for url in urls:
            try:
                parsed = fetch_feed(url, client=client)
                rows.append({"url": url, "kind": parsed.get("kind"),
                             "title": parsed.get("title"),
                             "items": len(parsed.get("items") or []),
                             "not_modified": parsed.get("not_modified"),
                             "error": None})
            except Exception as exc:  # noqa: BLE001 - 逐条报告，不中断
                rows.append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
        print(json.dumps({"dry_run": rows}, ensure_ascii=False, indent=2) if args.json
              else "\n".join(f"{r.get('kind') or '-':6} {r.get('items', '-'):>4} 条  {r['url']}"
                             f"{'  ERROR: ' + r['error'] if r.get('error') else ''}" for r in rows))
        failed = [r for r in rows if r.get("error")]
        return 1 if (args.strict and failed) else 0

    feeds = load_feed_config(args.config)
    for url in args.feed:
        feeds.append({"id": f"adhoc_{abs(hash(url)) % 10**8}", "name": url, "url": url,
                      "kind": "", "category": "adhoc", "enabled": "true"})

    with IntelDB(args.db) as db:
        if args.init:
            print(json.dumps({"db": str(args.db), "stats": db.stats()}, ensure_ascii=False))
            return 0
        with db.tx() as conn:
            results = collect(db, conn, feeds, client=client, limit_per_feed=args.limit)
        stats = db.stats()

    failed = [r for r in results if r.get("error")]
    total_inserted = sum(r.get("inserted", 0) for r in results)
    total_deduped = sum(r.get("deduped", 0) for r in results)
    payload = {"feeds": len(results), "inserted": total_inserted, "deduped": total_deduped,
               "failed": len(failed), "results": results, "db_stats": stats}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for row in results:
            mark = "FAIL" if row.get("error") else row.get("status", "?")
            print(f"{mark:16} {row['source_id']:28} +{row.get('inserted', 0):<3} "
                  f"dup={row.get('deduped', 0):<3} {row.get('error') or ''}")
        print(f"\nfeed={len(results)} inserted={total_inserted} deduped={total_deduped} "
              f"failed={len(failed)}｜库内 {stats}")
    return 1 if (args.strict and failed) else 0


if __name__ == "__main__":
    sys.exit(main())
