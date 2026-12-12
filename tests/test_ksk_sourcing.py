#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Licence-honest material sourcing: mapping, failure modes, local scan, manifest.

Offline by default — every network call is replaced by a fake transport, so the
suite is deterministic and runs on a host with no internet.  The four rules
under test are the ones the rights gate depends on:

1. a licence code is mapped explicitly, never guessed from free text;
2. a provider that answers with nothing raises, it does not return empty success;
3. a local directory is ``USER_OWNED`` and not marked redistributable;
4. ``publishable_count`` counts only CC0 / AUTHORIZED / USER_OWNED.
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.licensing import LicenseStatus  # noqa: E402
from ksk_platform.video import sourcing  # noqa: E402

CHECKS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        print(f"FAIL {name}: {detail}")
        sys.exit(1)
    CHECKS.append(name)
    print(f"PASS {name}")


class FakeResponse:
    def __init__(self, payload: dict, status: int = 200):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)[:200]

    def json(self) -> dict:
        return self._payload


class FakeCtx:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.events: list[tuple] = []

    def output_dir(self, name: str) -> Path:
        p = self.workspace / name
        p.mkdir(parents=True, exist_ok=True)
        return p

    def log(self, event: str, payload: dict | None = None, level: str = "INFO") -> None:
        self.events.append((event, payload or {}))


# ------------------------------------------------------------------ 1. mapping
def test_license_mapping() -> None:
    cases = {
        "cc0": LicenseStatus.CC0,
        "by": LicenseStatus.AUTHORIZED,
        "by-sa": LicenseStatus.AUTHORIZED,
        "by-nc": LicenseStatus.LICENSE_REQUIRED,     # must NOT read as commercial
        "by-nd": LicenseStatus.LICENSE_REQUIRED,
        "by-nc-nd": LicenseStatus.LICENSE_REQUIRED,
    }
    for code, expected in cases.items():
        status, out_code, _ = sourcing._normalize_license(code)
        check(f"licence {code} -> {expected.value}", status is expected, f"got {status}")
        check(f"licence {code} keeps its code", out_code == code, f"got {out_code!r}")

    status, _, reason = sourcing._normalize_license("weird-license-2.0")
    check("unknown code -> UNKNOWN", status is LicenseStatus.UNKNOWN, str(status))
    check("unknown code explains itself", "unrecognised" in reason, reason)

    status, _, reason = sourcing._normalize_license("")
    check("empty code -> UNKNOWN", status is LicenseStatus.UNKNOWN)
    check("empty code explains itself", "no licence code" in reason, reason)

    pub = sourcing._friendly_license(LicenseStatus.CC0, "cc0", "")
    check("cc0 is commercial+modify+redistribute",
          pub["commercial_use"] is True and pub["modify_allowed"] is True
          and pub["redistribute_allowed"] is True, json.dumps(pub, ensure_ascii=False))
    nd = sourcing._friendly_license(LicenseStatus.LICENSE_REQUIRED, "by-nd", "")
    check("by-nd blocks modification", nd["modify_allowed"] is False, json.dumps(nd, ensure_ascii=False))


# ------------------------------------------------------------- 2. openverse
def test_openverse_parsing() -> None:
    payload = {"results": [
        {"title": "A", "url": "https://x/a.jpg", "license": "by", "license_url": "https://cc/by",
         "foreign_landing_url": "https://src/a", "creator": "ann", "attribution": "A by ann",
         "width": 100, "height": 50, "source": "flickr"},
        {"title": "B", "url": "https://x/b.jpg", "license": "cc0", "license_url": "https://cc/0",
         "foreign_landing_url": "https://src/b", "creator": "", "attribution": "",
         "width": 10, "height": 10, "source": "met"},
        {"title": "no-url", "license": "by"},
    ]}
    original = sourcing.requests.get
    sourcing.requests.get = lambda *a, **k: FakeResponse(payload)
    try:
        items = sourcing.search_openverse("tech", 5, 5)
    finally:
        sourcing.requests.get = original
    check("openverse drops items without a url", len(items) == 2, f"got {len(items)}")
    check("openverse keeps CC BY as AUTHORIZED", items[0]["license"]["status"] == "AUTHORIZED")
    check("openverse keeps CC0 as CC0", items[1]["license"]["status"] == "CC0")
    check("openverse carries attribution text", items[0]["license"]["attribution_text"] == "A by ann")
    check("openverse asset_id is stable", items[0]["asset_id"].startswith("asset_"), items[0]["asset_id"])


# ------------------------------------------------------------- 3. wikimedia
def test_wikimedia_parsing() -> None:
    payload = {"query": {"pages": {"1": {"title": "File:Tree.jpg", "imageinfo": [{
        "url": "https://w/tree.jpg", "thumburl": "https://w/tree_1280.jpg",
        "descriptionurl": "https://w/File:Tree.jpg", "width": 2000, "height": 1000,
        "extmetadata": {
            "LicenseShortName": {"value": "CC BY-NC 4.0"},
            "LicenseUrl": {"value": "https://cc/by-nc"},
            "Artist": {"value": "someone"},
            "Credit": {"value": "credit line"},
        },
    }]}}}}
    original = sourcing.requests.get
    sourcing.requests.get = lambda *a, **k: FakeResponse(payload)
    try:
        items = sourcing.search_wikimedia("tree", 3, 5)
    finally:
        sourcing.requests.get = original
    check("wikimedia returns one item", len(items) == 1, str(len(items)))
    check("wikimedia allows modification",
          items[0]["license"]["modify_allowed"] is True, json.dumps(items[0]["license"], ensure_ascii=False))


# ------------------------------------------------------- 4. failure honesty
def test_failure_is_not_empty_success() -> None:
    original = sourcing.requests.get

    def boom(*a, **k):
        raise sourcing.requests.RequestException("network down")

    sourcing.requests.get = boom
    try:
        try:
            sourcing.material_search({"query": "anything", "limit": 2})
        except sourcing.SourcingUnavailable as exc:
            check("network failure raises SourcingUnavailable", True)
            check("failure names every backend tried",
                  "openverse" in str(exc) and "wikimedia" in str(exc), str(exc))
        else:
            check("network failure raises SourcingUnavailable", False, "returned success instead")

        # HTTP 500 and 0-hit must also raise, not pretend.
        sourcing.requests.get = lambda *a, **k: FakeResponse({"results": []}, status=500)
        try:
            sourcing.material_search({"query": "x", "source": "openverse"})
        except sourcing.SourcingUnavailable as exc:
            check("HTTP 500 raises", "HTTP 500" in str(exc), str(exc))
        else:
            check("HTTP 500 raises", False, "returned success")

        sourcing.requests.get = lambda *a, **k: FakeResponse({"results": []})
        try:
            sourcing.material_search({"query": "x", "source": "openverse"})
        except sourcing.SourcingUnavailable as exc:
            check("0 results raises", "0 results" in str(exc), str(exc))
        else:
            check("0 results raises", False, "returned success")
    finally:
        sourcing.requests.get = original


# ------------------------------------------------------------ 5. local scan
def test_local_source() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "assets"
        root.mkdir()
        (root / "a.mp4").write_bytes(b"\x00" * 10)
        (root / "b.png").write_bytes(b"\x00" * 10)
        (root / "notes.txt").write_text("ignore me")

        items = sourcing.search_local(root, 5)
        check("local scan finds media only", len(items) == 2, str(len(items)))
        check("local scan marks USER_OWNED",
              all(i["license"]["status"] == "USER_OWNED" for i in items))
        check("local scan does not claim redistribution",
              all(i["license"]["redistribute_allowed"] is False for i in items))
        check("local scan tags images",
              any(i["kind"] == "image" for i in items) and any(i["kind"] == "video" for i in items))

        ctx = FakeCtx(Path(tmp) / "ws")
        manifest = sourcing.material_search({"source": "local", "local_dir": str(root)}, ctx)
        check("local manifest counts 2", manifest["count"] == 2, str(manifest["count"]))
        check("local manifest is all publishable", manifest["publishable_count"] == 2)
        check("manifest written to workspace",
              Path(manifest["manifest_path"]).is_file(), manifest.get("manifest_path"))
        check("manifest schema is versioned", manifest["schema"] == "material-search-v1")
        check("event logged", any(e[0] == "material_search" for e in ctx.events))


# ------------------------------------------------- 6. publishable_count gate
def test_publishable_gate() -> None:
    payload = {"results": [
        {"title": "ok", "url": "https://x/ok.jpg", "license": "cc0", "license_url": ""},
        {"title": "attr", "url": "https://x/attr.jpg", "license": "by", "license_url": ""},
        {"title": "nc", "url": "https://x/nc.jpg", "license": "by-nc", "license_url": ""},
        {"title": "weird", "url": "https://x/w.jpg", "license": "proprietary-x", "license_url": ""},
    ]}
    original = sourcing.requests.get
    sourcing.requests.get = lambda *a, **k: FakeResponse(payload)
    try:
        manifest = sourcing.material_search({"query": "q", "limit": 4, "source": "openverse"})
    finally:
        sourcing.requests.get = original
    check("all four items returned", manifest["count"] == 4, str(manifest["count"]))
    check("only CC0 + AUTHORIZED are publishable",
          manifest["publishable_count"] == 2, str(manifest["publishable_count"]))
    summary = manifest["licence_summary"]
    check("licence summary buckets by status",
          summary.get("CC0") == 1 and summary.get("AUTHORIZED") == 1
          and summary.get("LICENSE_REQUIRED") == 1 and summary.get("UNKNOWN") == 1,
          json.dumps(summary))
    check("boundary note is explicit", "UNKNOWN" in manifest["boundary"], manifest["boundary"])


def main() -> int:
    test_license_mapping()
    test_openverse_parsing()
    test_wikimedia_parsing()
    test_failure_is_not_empty_success()
    test_local_source()
    test_publishable_gate()
    print(f"\nPASS test_ksk_sourcing: {len(CHECKS)} checks "
          f"(licence map / openverse / wikimedia / failure honesty / local / publishable gate)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
