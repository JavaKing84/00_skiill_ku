"""Four-agent topology discovery.

The repository has exactly four numbered business agents (01-04).  This module
reads ``config/agents.yaml`` and verifies, against the live filesystem and the
capability registry, that each agent directory, skill entry and runtime still
exist.  It is intentionally read-only.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from .config import ROOT
from .registry import CapabilityRegistry

MANIFEST = ROOT / "config" / "agents.yaml"
AGENT_DIR_RE = re.compile(r"^\d{2}_")


def load_manifest(path: Path | None = None) -> dict:
    p = Path(path) if path else MANIFEST
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def discover(registry: CapabilityRegistry | None = None,
             manifest_path: Path | None = None) -> dict:
    """Verify the four agents, their assets and their executable runtimes."""
    manifest = load_manifest(manifest_path)
    declared = manifest.get("agents") or []
    reg = registry or CapabilityRegistry()
    errors: list[str] = []
    agents: list[dict] = []

    ids = [str(a.get("id")) for a in declared]
    if ids != ["01", "02", "03", "04"]:
        errors.append(f"agent ids must be continuous 01-04, got {ids}")

    for spec in declared:
        directory = ROOT / str(spec.get("directory") or "")
        skill = ROOT / str(spec.get("skill") or "")
        prefix = str(spec.get("runtime_prefix") or "")
        runtime = [c for c in reg.all()
                   if c.id.startswith(prefix) and c.executable]
        entry = {
            "id": str(spec.get("id")),
            "name": spec.get("name"),
            "domain": spec.get("domain"),
            "directory": str(directory.relative_to(ROOT)) if directory.exists() else str(spec.get("directory")),
            "dir_exists": directory.is_dir(),
            "skill_exists": skill.is_file(),
            "runtime": [c.id for c in runtime],
            "runtime_count": len(runtime),
        }
        if not entry["dir_exists"]:
            errors.append(f"{entry['id']} directory missing: {directory}")
        if not entry["skill_exists"]:
            errors.append(f"{entry['id']} skill missing: {skill}")
        if not runtime:
            errors.append(f"{entry['id']} has no executable runtime capability ({prefix}*)")
        agents.append(entry)

    numbered = sorted(p.name for p in ROOT.iterdir()
                      if p.is_dir() and AGENT_DIR_RE.match(p.name))
    expected = sorted(str(a.get("directory")) for a in declared)
    if numbered != expected:
        errors.append(f"top-level numbered directories mismatch: {numbered} != {expected}")

    return {"ok": not errors, "agents": agents, "numbered_dirs": numbered,
            "errors": errors, "manifest": str(MANIFEST.relative_to(ROOT))}
