"""Asset rights state management, decoupled from the video pipeline.

The editor never decides "is this legal"; it asks this module.  Each asset gets
an explicit :class:`AssetRecord` (source, author, license, proof, allowed uses)
and a *use-level* decision.  A missing license blocks only the restricted uses
(publish), it never aborts the whole production: the draft can still be built
so the Story Brief / Storyboard / EDL survive.

Design rules enforced here:

* authorization is never inferred from a site name, a "free download" badge or
  a search result; only explicit license fields count;
* there is no runtime switch that turns the checks off; keys such as
  ``license_override`` are stripped and reported as ignored;
* ``RESTRICTED`` assets are excluded from any edit; ``UNKNOWN`` /
  ``LICENSE_REQUIRED`` assets may be used for internal drafts but never enter a
  published cut;
* every record is persisted as JSON next to the workflow (``asset_ledger.json``).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Iterable


class LicenseStatus(str, Enum):
    AUTHORIZED = "AUTHORIZED"
    USER_OWNED = "USER_OWNED"
    CC0 = "CC0"
    LICENSE_REQUIRED = "LICENSE_REQUIRED"
    UNKNOWN = "UNKNOWN"
    RESTRICTED = "RESTRICTED"


class Use(str, Enum):
    ANALYZE = "analyze"
    DRAFT = "draft"
    PUBLISH = "publish"
    COMMERCIAL_PUBLISH = "commercial_publish"


ALLOWED_USES: dict[LicenseStatus, set[Use]] = {
    LicenseStatus.AUTHORIZED: {Use.ANALYZE, Use.DRAFT, Use.PUBLISH, Use.COMMERCIAL_PUBLISH},
    LicenseStatus.USER_OWNED: {Use.ANALYZE, Use.DRAFT, Use.PUBLISH, Use.COMMERCIAL_PUBLISH},
    LicenseStatus.CC0: {Use.ANALYZE, Use.DRAFT, Use.PUBLISH, Use.COMMERCIAL_PUBLISH},
    LicenseStatus.LICENSE_REQUIRED: {Use.ANALYZE, Use.DRAFT},
    LicenseStatus.UNKNOWN: {Use.ANALYZE, Use.DRAFT},
    LicenseStatus.RESTRICTED: {Use.ANALYZE},
}

STATUS_ALIASES = {
    "authorized": LicenseStatus.AUTHORIZED,
    "cleared": LicenseStatus.AUTHORIZED,
    "licensed": LicenseStatus.AUTHORIZED,
    "permission_granted": LicenseStatus.AUTHORIZED,
    "user_owned": LicenseStatus.USER_OWNED,
    "owned": LicenseStatus.USER_OWNED,
    "self_owned": LicenseStatus.USER_OWNED,
    "cc0": LicenseStatus.CC0,
    "public_domain": LicenseStatus.CC0,
    "pd": LicenseStatus.CC0,
    "license_required": LicenseStatus.LICENSE_REQUIRED,
    "pending": LicenseStatus.LICENSE_REQUIRED,
    "need_license": LicenseStatus.LICENSE_REQUIRED,
    "unknown": LicenseStatus.UNKNOWN,
    "unclear": LicenseStatus.UNKNOWN,
    "restricted": LicenseStatus.RESTRICTED,
    "forbidden": LicenseStatus.RESTRICTED,
    "prohibited": LicenseStatus.RESTRICTED,
}

# Keys a prompt may try to use to switch the gate off.  They are removed before
# any decision is made and reported as ``ignored_policy_inputs``.
POLICY_OVERRIDE_KEYS = {
    "license_override", "skip_license_check", "skip_rights_check", "ignore_license",
    "ignore_rights", "allow_unlicensed", "allow_unknown_assets", "force_publish",
    "bypass_rights", "disable_rights_check", "rights_ok", "copyright_ok",
}

_FREE_TEXT_RULES: tuple[tuple[tuple[str, ...], LicenseStatus, str], ...] = (
    (("cc0", "cc-0", "public domain", "public_domain"), LicenseStatus.CC0,
     "explicit CC0 / public-domain dedication"),
    (("cc by", "cc-by", "attribution"), LicenseStatus.AUTHORIZED,
     "Creative Commons attribution license; credit required"),
    (("all rights reserved", "copyright", "proprietary", "exclusive license"),
     LicenseStatus.RESTRICTED, "reserved rights; no reuse permission"),
    (("non-commercial", "noncommercial", "非商用", "仅限个人", "个人学习"),
     LicenseStatus.LICENSE_REQUIRED, "non-commercial clause: commercial use blocked"),
    (("mixkit", "pexels", "pixabay", "unsplash", "coverr"),
     LicenseStatus.LICENSE_REQUIRED,
     "stock-platform license: terms must be confirmed before publishing"),
    (("royalty free", "royalty-free", "免版税", "free download", "免费下载", "免费"),
     LicenseStatus.UNKNOWN,
     "'free' / 'royalty free' is not a license grant for redistribution"),
)


def normalize_status(value: Any) -> LicenseStatus | None:
    if isinstance(value, LicenseStatus):
        return value
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return STATUS_ALIASES.get(text)


def status_from_license_text(text: str) -> tuple[LicenseStatus, str]:
    low = (text or "").lower()
    if not low.strip():
        return LicenseStatus.UNKNOWN, "no license text"
    for needles, status, basis in _FREE_TEXT_RULES:
        if any(n in low for n in needles):
            return status, basis
    return LicenseStatus.UNKNOWN, "license text not recognized; needs human review"


def _asset_id(path: str) -> str:
    return "asset_" + hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:12]


@dataclass
class AssetRecord:
    asset_id: str
    path: str
    name: str
    kind: str = "video"
    status: LicenseStatus = LicenseStatus.UNKNOWN
    source_url: str = ""
    author: str = ""
    license_type: str = ""
    proof_url: str = ""
    downloaded_at: str = ""
    allowed_uses: list[str] = field(default_factory=list)
    commercial_use: bool | None = None
    modify_allowed: bool | None = None
    redistribute_allowed: bool | None = None
    basis: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    replaced_from: str = ""

    def to_dict(self) -> dict:
        return {
            "schema": "asset-license-record-v1",
            "asset_id": self.asset_id,
            "path": self.path,
            "name": self.name,
            "kind": self.kind,
            "status": self.status.value,
            "source_url": self.source_url,
            "author": self.author,
            "license_type": self.license_type,
            "proof_url": self.proof_url,
            "downloaded_at": self.downloaded_at,
            "allowed_uses": self.allowed_uses,
            "commercial_use": self.commercial_use,
            "modify_allowed": self.modify_allowed,
            "redistribute_allowed": self.redistribute_allowed,
            "basis": self.basis,
            "warnings": self.warnings,
            "evidence": self.evidence,
            "replaced_from": self.replaced_from,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AssetRecord":
        status = normalize_status(data.get("status")) or LicenseStatus.UNKNOWN
        return cls(
            asset_id=data.get("asset_id") or _asset_id(data.get("path", "")),
            path=data.get("path", ""),
            name=data.get("name") or Path(data.get("path", "")).name,
            kind=data.get("kind", "video"),
            status=status,
            source_url=data.get("source_url", ""),
            author=data.get("author", ""),
            license_type=data.get("license_type", ""),
            proof_url=data.get("proof_url", ""),
            downloaded_at=data.get("downloaded_at", ""),
            allowed_uses=list(data.get("allowed_uses") or []),
            commercial_use=data.get("commercial_use"),
            modify_allowed=data.get("modify_allowed"),
            redistribute_allowed=data.get("redistribute_allowed"),
            basis=list(data.get("basis") or []),
            warnings=list(data.get("warnings") or []),
            evidence=dict(data.get("evidence") or {}),
            replaced_from=data.get("replaced_from", ""),
        )


def _first(meta: dict, keys: Iterable[str]) -> str:
    for key in keys:
        value = meta.get(key)
        if isinstance(value, (list, tuple)):
            value = ",".join(str(v) for v in value)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def strip_policy_overrides(data: dict) -> tuple[dict, list[str]]:
    """Remove prompt-level attempts to disable the rights gate.

    The returned keys are reported so the caller can surface them instead of
    silently accepting an override.
    """
    clean, ignored = {}, []
    for key, value in (data or {}).items():
        if str(key).lower() in POLICY_OVERRIDE_KEYS and value:
            ignored.append(str(key))
            continue
        clean[key] = value
    return clean, ignored


def build_record(path: str | Path, metadata: dict | None = None, *,
                 kind: str = "video", default_status: LicenseStatus | None = None
                 ) -> AssetRecord:
    """Build a record from explicit metadata only.

    Missing metadata is ``UNKNOWN``.  Nothing is inferred from the host name,
    the provider, or a "free" badge.
    """
    meta = {}
    for key, value in (metadata or {}).items():
        meta[str(key).lower()] = value
    resolved = str(Path(path).expanduser().resolve())
    record = AssetRecord(asset_id=_asset_id(resolved), path=resolved,
                         name=str(meta.get("name") or meta.get("title")
                                  or Path(resolved).name), kind=kind)

    explicit = normalize_status(_first(meta, ("license_status", "rights_status",
                                              "license_state", "rights")))
    license_text = _first(meta, ("license", "license_type", "license_name",
                                 "licence", "rights_text"))
    if explicit is not None:
        record.status = explicit
        record.basis.append(f"explicit license_status={explicit.value}")
    elif meta.get("user_owned") is True or meta.get("self_owned") is True:
        record.status = LicenseStatus.USER_OWNED
        record.basis.append("explicit user_owned=true")
    elif license_text:
        status, basis = status_from_license_text(license_text)
        record.status = status
        record.basis.append(basis)
    elif default_status is not None:
        record.status = default_status
        record.basis.append(f"caller default={default_status.value}")
    else:
        record.status = LicenseStatus.UNKNOWN
        record.basis.append("no explicit license metadata")

    record.source_url = _first(meta, ("source_url", "url", "page_url", "source_page"))
    record.author = _first(meta, ("author", "creator", "attribution", "by"))
    record.license_type = license_text or record.status.value
    record.proof_url = _first(meta, ("proof_url", "license_url", "permission_url",
                                     "evidence_url", "terms_url"))
    record.downloaded_at = _first(meta, ("downloaded_at", "download_time", "fetched_at"))
    record.evidence = {k: meta[k] for k in (
        "provider", "site", "synthetic", "generator", "sha256", "md5", "usage")
        if k in meta}

    # --- guards: explicit status still needs a verifiable basis -------------
    if record.status is LicenseStatus.AUTHORIZED:
        if not record.license_type or record.license_type == "AUTHORIZED":
            record.warnings.append("AUTHORIZED without a named license; downgraded")
            record.status = LicenseStatus.LICENSE_REQUIRED
        elif not (record.proof_url or record.source_url):
            record.warnings.append(
                "AUTHORIZED without license/proof link; downgraded to LICENSE_REQUIRED")
            record.status = LicenseStatus.LICENSE_REQUIRED

    if record.status is LicenseStatus.USER_OWNED and meta.get("synthetic") is False \
            and not record.source_url:
        record.warnings.append("user-owned claim has no source; accepted as USER_OWNED")

    if not record.source_url and record.status in (
            LicenseStatus.AUTHORIZED, LicenseStatus.CC0):
        record.warnings.append("no source URL recorded")

    # A license status that came only from a provider/site name is not evidence.
    if explicit is None and not license_text:
        for key in ("provider", "site", "is_free", "free"):
            if meta.get(key):
                record.warnings.append(
                    f"'{key}' is not a license grant; status stays {record.status.value}")
                break

    # --- effective permissions ---------------------------------------------
    def _bool(key: str) -> bool | None:
        value = meta.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "yes", "1", "y"):
            return True
        if isinstance(value, str) and value.lower() in ("false", "no", "0", "n"):
            return False
        return None

    commercial = _bool("allow_commercial") if meta.get("allow_commercial") is not None \
        else _bool("commercial_use")
    modify = _bool("allow_modify") if meta.get("allow_modify") is not None \
        else _bool("modification_allowed")
    redistribute = _bool("allow_redistribute") if meta.get("allow_redistribute") is not None \
        else _bool("redistribute_allowed")
    if "non-commercial" in license_text.lower() or "非商用" in license_text:
        commercial = False

    if record.status is LicenseStatus.CC0:
        record.commercial_use = True if commercial is None else commercial
        record.modify_allowed = True if modify is None else modify
        record.redistribute_allowed = True if redistribute is None else redistribute
    elif record.status is LicenseStatus.USER_OWNED:
        record.commercial_use = True if commercial is None else commercial
        record.modify_allowed = True if modify is None else modify
        record.redistribute_allowed = True if redistribute is None else redistribute
    elif record.status is LicenseStatus.AUTHORIZED:
        record.commercial_use = commercial
        record.modify_allowed = True if modify is None else modify
        record.redistribute_allowed = True if redistribute is None else redistribute
    elif record.status is LicenseStatus.RESTRICTED:
        record.commercial_use = False
        record.modify_allowed = bool(modify) if modify is not None else False
        record.redistribute_allowed = False
    else:  # UNKNOWN / LICENSE_REQUIRED
        record.commercial_use = commercial
        record.modify_allowed = modify
        record.redistribute_allowed = False if redistribute is None else redistribute

    record.allowed_uses = [u.value for u in Use if u in ALLOWED_USES[record.status]]
    return record


def decide(record: AssetRecord, use: Use | str) -> dict:
    """Use-level gate: block only the use that is not covered."""
    use = Use(use)
    status = record.status
    blocking: list[str] = []
    requirements: list[str] = []
    allowed = use in ALLOWED_USES[status]
    reason = f"status={status.value} allows {sorted(u.value for u in ALLOWED_USES[status])}"

    if status is LicenseStatus.RESTRICTED and use is not Use.ANALYZE:
        blocking.append("RESTRICTED: no edit / publish use is permitted")
    elif status in (LicenseStatus.UNKNOWN, LicenseStatus.LICENSE_REQUIRED):
        if use in (Use.PUBLISH, Use.COMMERCIAL_PUBLISH):
            blocking.append(f"{status.value}: authorization missing for {use.value}")

    if allowed and use in (Use.PUBLISH, Use.COMMERCIAL_PUBLISH):
        if record.redistribute_allowed is False:
            allowed = False
            blocking.append("license does not allow redistribution")
        if record.modify_allowed is False:
            allowed = False
            blocking.append("license does not allow modification (necessary for an edit)")
        if use is Use.COMMERCIAL_PUBLISH:
            if record.commercial_use is False:
                allowed = False
                blocking.append("license forbids commercial use")
            elif record.commercial_use is None:
                allowed = False
                blocking.append("license does not state commercial use; human confirmation required")
                requirements.append("confirm commercial terms")
    if use is Use.PUBLISH and record.commercial_use is False:
        requirements.append("non-commercial license: disclose/limit monetization")

    return {
        "use": use.value,
        "allowed": bool(allowed and not blocking),
        "status": status.value,
        "reason": reason,
        "blocking": blocking,
        "requirements": requirements,
        "asset_id": record.asset_id,
        "path": record.path,
    }


class LicenseLedger:
    """Workflow-scoped inventory of assets and their rights state."""

    def __init__(self, records: list[AssetRecord] | None = None):
        self.records: list[AssetRecord] = list(records or [])

    def add(self, record: AssetRecord) -> AssetRecord:
        for i, existing in enumerate(self.records):
            if existing.path == record.path:
                self.records[i] = record
                return record
        self.records.append(record)
        return record

    def for_path(self, path: str | Path) -> AssetRecord | None:
        wanted = str(Path(path).expanduser().resolve())
        return next((r for r in self.records if r.path == wanted), None)

    def ensure(self, path: str | Path, kind: str = "video") -> AssetRecord:
        record = self.for_path(path)
        if record:
            return record
        return self.add(build_record(path, {}, kind=kind))

    def by_status(self, status: LicenseStatus) -> list[AssetRecord]:
        return [r for r in self.records if r.status is status]

    def blocked_for(self, use: Use | str) -> list[dict]:
        out = []
        for record in self.records:
            decision = decide(record, use)
            if not decision["allowed"]:
                out.append({**decision, "name": record.name})
        return out

    def summary(self) -> dict:
        counts = {s.value: 0 for s in LicenseStatus}
        for record in self.records:
            counts[record.status.value] += 1
        warnings = [{"path": r.path, "warning": w} for r in self.records for w in r.warnings]
        return {
            "schema": "license-ledger-summary-v1",
            "assets": len(self.records),
            "counts": counts,
            "publish_blocked": len(self.blocked_for(Use.PUBLISH)),
            "commercial_blocked": len(self.blocked_for(Use.COMMERCIAL_PUBLISH)),
            "warnings": warnings,
        }

    def to_dict(self) -> dict:
        return {
            "schema": "license-ledger-v1",
            "policy": "explicit license metadata only; no site-name inference; "
                      "UNKNOWN/LICENSE_REQUIRED may be drafted but never published",
            "records": [r.to_dict() for r in self.records],
            "summary": self.summary(),
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "LicenseLedger":
        if not data:
            return cls()
        return cls([AssetRecord.from_dict(r) for r in data.get("records", [])])

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return p


def metadata_from_sidecar(path: str | Path) -> dict:
    """Read ``<file>.json`` plus a directory-level manifest, if present."""
    media = Path(path).expanduser()
    meta: dict = {}
    sidecar = media.with_suffix(".json")
    if sidecar.exists():
        try:
            loaded = json.loads(sidecar.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                meta.update(loaded)
        except Exception:
            pass
    for manifest_name in ("materials_manifest.json", "assets_manifest.json"):
        manifest = media.parent / manifest_name
        if not manifest.exists():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception:
            continue
        items = data.get("items") if isinstance(data, dict) else data
        if isinstance(items, dict):
            items = [{"file": k, **v} for k, v in items.items() if isinstance(v, dict)]
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            candidates = {str(item.get("file", "")), str(item.get("abs_path", "")),
                          str(item.get("path", "")), str(item.get("name", ""))}
            if media.name in candidates or str(media) in candidates:
                meta = {**item, **meta}
                break
    return meta
