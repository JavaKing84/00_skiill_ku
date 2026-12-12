"""Video material sourcing — real search backends, explicit licences.

Why this module exists
----------------------
``video.material_search`` used to be a registry entry with no implementation:
every planning run hit ``BLOCKED / no search API configured``.  That is honest
but useless.  This module gives it a real backend that needs **no API key** and
returns the licence fields the rights gate actually reads, so sourced material
can flow into the normal pipeline instead of stalling at the first shot.

Design rules inherited from :mod:`ksk_platform.licensing`
--------------------------------------------------------
* a licence is never inferred from a platform name or a "free download" badge;
  only the provider's explicit licence field counts;
* mapping is conservative — an unrecognised code becomes ``UNKNOWN``, which may
  enter a draft but never a published cut;
* a network failure is reported as a failure, never as an empty success.

Backends
--------
* ``openverse``  — aggregates ~800M CC-licensed works, no key, returns
  ``license`` / ``license_url`` / ``attribution`` per item;
* ``wikimedia``  — Commons file search, no key;
* ``local``      — index a directory the user already owns (bypasses the network
  entirely and marks everything ``USER_OWNED``).

Everything else (Pexels / Pixabay / Unsplash) requires a key and is deliberately
left out rather than half-wired.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import requests

from ..licensing import LicenseStatus

OPENVERSE_ENDPOINT = "https://api.openverse.org/v1/images/"
WIKIMEDIA_ENDPOINT = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "ksk-platform/2.7 (material sourcing; contact via repo)"

# CC licence codes -> (LicenseStatus, human reason).  Deliberately explicit:
# "by-nc" does NOT contain the substring "non-commercial", so free-text matching
# would misclassify it.  Anything absent here stays UNKNOWN.
LICENSE_MAP: dict[str, tuple[LicenseStatus, str]] = {
    "cc0": (LicenseStatus.CC0, "CC0 public-domain dedication"),
    "pdm": (LicenseStatus.CC0, "public-domain mark"),
    "by": (LicenseStatus.AUTHORIZED, "CC BY: attribution required, commercial allowed"),
    "by-sa": (LicenseStatus.AUTHORIZED, "CC BY-SA: attribution + share-alike"),
    "by-nc": (LicenseStatus.LICENSE_REQUIRED, "CC BY-NC: non-commercial only"),
    "by-nc-sa": (LicenseStatus.LICENSE_REQUIRED, "CC BY-NC-SA: non-commercial + share-alike"),
    "by-nd": (LicenseStatus.LICENSE_REQUIRED, "CC BY-ND: no derivatives allowed"),
    "by-nc-nd": (LicenseStatus.LICENSE_REQUIRED, "CC BY-NC-ND: non-commercial, no derivatives"),
}


class SourcingUnavailable(RuntimeError):
    """Raised when no backend can answer — never downgraded to an empty result."""


def _normalize_license(code: str, license_url: str = "") -> tuple[LicenseStatus, str, str]:
    raw = (code or "").strip().lower()
    key = raw.replace("_", "-")
    if key in LICENSE_MAP:
        status, basis = LICENSE_MAP[key]
        return status, raw, basis
    if not raw:
        return LicenseStatus.UNKNOWN, "", "provider returned no licence code"
    if "publicdomain" in raw or "public-domain" in raw:
        return LicenseStatus.CC0, raw, "public-domain dedication"
    return LicenseStatus.UNKNOWN, raw, f"unrecognised licence code {raw!r}; needs human review"


def _friendly_license(status: LicenseStatus, code: str, url: str) -> dict[str, Any]:
    commercial = status in (LicenseStatus.CC0, LicenseStatus.AUTHORIZED, LicenseStatus.USER_OWNED)
    modify = code not in ("by-nd", "by-nc-nd")
    return {
        "status": status.value,
        "license_type": code or "UNKNOWN",
        "license_url": url,
        "commercial_use": commercial,
        "modify_allowed": modify,
        "redistribute_allowed": status in (LicenseStatus.CC0, LicenseStatus.USER_OWNED),
    }


def _asset_id(url: str) -> str:
    return "asset_" + hashlib.sha256(str(url).encode("utf-8")).hexdigest()[:12]


def _get(url: str, params: dict | None, timeout: float) -> dict:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    try:
        response = requests.get(url, params=params, headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise SourcingUnavailable(f"{url}: {type(exc).__name__}: {exc}") from exc
    if response.status_code != 200:
        raise SourcingUnavailable(f"{url}: HTTP {response.status_code} {response.text[:160]}")
    try:
        return response.json()
    except ValueError as exc:
        raise SourcingUnavailable(f"{url}: response is not JSON") from exc


# --------------------------------------------------------------- openverse
def search_openverse(query: str, limit: int, timeout: float,
                     license_type: str | None = None) -> list[dict]:
    params: dict[str, Any] = {
        "q": query,
        "page_size": max(1, min(limit, 50)),
        "mature": "false",
    }
    if license_type:
        params["license"] = license_type
    payload = _get(OPENVERSE_ENDPOINT, params, timeout)
    items = payload.get("results") or []
    out: list[dict] = []
    for item in items:
        url = item.get("url") or ""
        if not url:
            continue
        code = str(item.get("license") or "") + (
            "-" + str(item.get("license_version") or "") if item.get("license_version") else ""
        )
        bare_code = str(item.get("license") or "").strip().lower()
        status, license_type_out, basis = _normalize_license(bare_code, item.get("license_url") or "")
        out.append({
            "asset_id": _asset_id(url),
            "title": item.get("title") or "",
            "source": "openverse",
            "provider": item.get("source") or item.get("provider") or "",
            "source_url": item.get("foreign_landing_url") or url,
            "download_url": url,
            "creator": item.get("creator") or "",
            "creator_url": item.get("creator_url") or "",
            "attribution": item.get("attribution") or "",
            "width": item.get("width"),
            "height": item.get("height"),
            "license": {
                "status": status.value,
                "license_type": license_type_out or "",
                "license_url": item.get("license_url") or "",
                "reason": basis,
                "attribution_text": item.get("attribution") or "",
                **_friendly_license(status, bare_code, item.get("license_url") or ""),
            },
        })
    return out


# --------------------------------------------------------------- wikimedia
def search_wikimedia(query: str, limit: int, timeout: float) -> list[dict]:
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}",
        "gsrnamespace": "6",
        "gsrlimit": max(1, min(limit, 50)),
        "prop": "imageinfo",
        "iiprop": "url|size|extmetadata",
        "iiurlwidth": "1280",
    }
    payload = _get(WIKIMEDIA_ENDPOINT, params, timeout)
    pages = ((payload.get("query") or {}).get("pages") or {}).values()
    out: list[dict] = []
    for page in pages:
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        url = info.get("url") or ""
        if not url:
            continue
        short = (meta.get("LicenseShortName") or {}).get("value") or ""
        status, code, basis = _normalize_license(short.lower().replace("cc ", "").replace(" ", "-"),
                                                 (meta.get("LicenseUrl") or {}).get("value") or "")
        out.append({
            "asset_id": _asset_id(url),
            "title": page.get("title") or "",
            "source": "wikimedia",
            "provider": "wikimedia-commons",
            "source_url": info.get("descriptionurl") or url,
            "download_url": info.get("thumburl") or url,
            "creator": (meta.get("Artist") or {}).get("value") or "",
            "creator_url": "",
            "attribution": (meta.get("Credit") or {}).get("value") or "",
            "width": info.get("thumbwidth") or info.get("width"),
            "height": info.get("thumbheight") or info.get("height"),
            "license": {
                "status": status.value,
                "license_type": code or "",
                "license_url": (meta.get("LicenseUrl") or {}).get("value") or "",
                "reason": basis,
                "attribution_text": (meta.get("Credit") or {}).get("value") or "",
                **_friendly_license(status, code, (meta.get("LicenseUrl") or {}).get("value") or ""),
            },
        })
    return out


# ------------------------------------------------------------------- local
def search_local(root: Path, limit: int) -> list[dict]:
    exts = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".jpg", ".jpeg", ".png", ".webp"}
    if not root.is_dir():
        return []
    found: list[dict] = []
    for path in sorted(root.rglob("*")):
        if len(found) >= limit:
            break
        if path.suffix.lower() not in exts or not path.is_file():
            continue
        found.append({
            "asset_id": _asset_id(str(path)),
            "title": path.name,
            "source": "local",
            "provider": "local-disk",
            "source_url": str(path),
            "download_url": str(path),
            "creator": "operator",
            "creator_url": "",
            "attribution": "",
            "width": None,
            "height": None,
            "kind": "image" if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} else "video",
            "license": {
                "status": LicenseStatus.USER_OWNED.value,
                "license_type": "user_owned",
                "license_url": "",
                "reason": "read from the operator's own directory",
                "attribution_text": "",
                **_friendly_license(LicenseStatus.USER_OWNED, "user_owned", ""),
                "redistribute_allowed": False,
            },
        })
    return found


# ------------------------------------------------------------------ public
def material_search(input_data: dict | None = None, ctx: Any = None, **kwargs) -> dict:
    """Capability entrypoint: search CC-licensed media and return a manifest.

    Input keys
    ----------
    query     : str, required for network backends
    limit     : int, default 12
    source    : "auto" | "openverse" | "wikimedia" | "local"
    local_dir : str, required when source == "local"
    download  : bool, default False — fetch bytes into the workflow workspace
    license   : str, optional Openverse licence filter (cc0, by, by-sa, ...)
    """
    data = dict(input_data or {})
    data.update({k: v for k, v in kwargs.items() if v is not None})
    query = str(data.get("query") or "").strip()
    limit = int(data.get("limit") or 12)
    source = str(data.get("source") or "auto").lower()
    timeout = float(data.get("timeout") or 20)
    download = bool(data.get("download"))
    local_dir = data.get("local_dir")
    license_filter = data.get("license")

    started = time.time()
    errors: list[str] = []
    materials: list[dict] = []
    used_source = ""

    if source == "local" or (source == "auto" and local_dir):
        if not local_dir:
            raise SourcingUnavailable("source=local 需要 local_dir 指向一个已有素材目录")
        materials = search_local(Path(str(local_dir)).expanduser(), limit)
        used_source = "local"
        if not materials:
            errors.append(f"local:{local_dir}: no media files found")
    else:
        order = [source] if source in ("openverse", "wikimedia") else ["openverse", "wikimedia"]
        for backend in order:
            try:
                if backend == "openverse":
                    materials = search_openverse(query, limit, timeout, license_filter)
                else:
                    materials = search_wikimedia(query, limit, timeout)
                used_source = backend
                if materials:
                    break
                errors.append(f"{backend}: 0 results for {query!r}")
            except SourcingUnavailable as exc:
                errors.append(f"{backend}: {exc}")

    if not materials:
        raise SourcingUnavailable(
            "no backend returned material for query "
            f"{query!r}: " + "; ".join(errors or ["no backend attempted"])
        )

    # licence triage — keep the gate honest
    by_status: dict[str, int] = {}
    for item in materials:
        status = item["license"]["status"]
        by_status[status] = by_status.get(status, 0) + 1
    publishable = [m for m in materials
                   if m["license"]["status"] in (LicenseStatus.CC0.value,
                                                 LicenseStatus.AUTHORIZED.value,
                                                 LicenseStatus.USER_OWNED.value)]

    downloaded: list[str] = []
    if download and ctx is not None:
        out_dir = ctx.output_dir("sourced_assets")
        for item in materials[:limit]:
            url = item["download_url"]
            if str(item["source"]) == "local" and Path(url).is_file():
                downloaded.append(url)
                continue
            try:
                response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
                if response.status_code != 200:
                    errors.append(f"download {url}: HTTP {response.status_code}")
                    continue
                suffix = Path(url.split("?")[0]).suffix or ".jpg"
                target = out_dir / f"{item['asset_id']}{suffix}"
                target.write_bytes(response.content)
                item["local_path"] = str(target)
                downloaded.append(str(target))
            except requests.RequestException as exc:
                errors.append(f"download {url}: {type(exc).__name__}: {exc}")

    manifest = {
        "schema": "material-search-v1",
        "query": query,
        "backend": used_source,
        "count": len(materials),
        "licence_summary": by_status,
        "publishable_count": len(publishable),
        "materials": materials,
        "downloaded": downloaded,
        "errors": errors,
        "elapsed_ms": int((time.time() - started) * 1000),
        "boundary": ("licence fields come from the provider verbatim; "
                     "UNKNOWN never enters a published cut"),
    }

    if ctx is not None:
        manifest_path = ctx.output_dir("sourcing") / "assets_manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest["manifest_path"] = str(manifest_path)
        try:
            ctx.log("material_search", {"query": query, "backend": used_source,
                                       "count": len(materials)})
        except Exception:  # noqa: BLE001 - logging must never fail the capability
            pass
    return manifest
