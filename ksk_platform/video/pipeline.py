"""Executable video production capabilities.

Pipeline:
material_ingest -> story_brief -> shot_select -> storyboard -> rough_cut
-> final_render -> technical_qc -> editorial_qc -> package

``rough_cut`` is a real gate: if editorial evidence fails, it re-plans the
selection/EDL (bounded attempts) instead of covering the problem with effects.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from ..executor import CapabilityBlocked
from ..licensing import (LicenseLedger, Use, build_record, decide,
                         metadata_from_sidecar, strip_policy_overrides)
from .continuity import check_continuity
from .editorial_qc import editorial_markdown, score_editorial
from .materials import analyze_materials, public_shot_catalog
from .music import analyze_music
from .publish import check_publish, publish_markdown
from .render import (RenderError, render_final, render_rough_cut, technical_qc)
from .revision import apply_review
from .semantics import analyze_semantics, semantics_summary
from .selector import select_shots
from .story import build_story_brief
from .storyboard import (aspect_size, build_edl, build_storyboard,
                         compare_render_to_edl, validate_edl, write_edl,
                         write_storyboard)

CORE_MAX = 80.0
CORE_PASS = 64.0


def _out(ctx, name: str) -> Path:
    return ctx.output_dir(name)


def _write_json(data: Any, path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- capabilities
def material_ingest(input_data: dict, ctx) -> dict:
    clean, ignored_policy = strip_policy_overrides(input_data)
    materials = clean.get("materials") or []
    if isinstance(materials, str):
        materials = [materials]
    replacements = clean.get("replacements") or {}
    resolved: list[str] = []
    replaced: list[dict] = []
    for item in materials:
        original = str(Path(item).expanduser().resolve())
        target = replacements.get(item) or replacements.get(original) or ""
        if target:
            resolved_path = str(Path(target).expanduser().resolve())
            replaced.append({"from": original, "to": resolved_path})
            resolved.append(resolved_path)
        else:
            resolved.append(original)
    resolved = list(dict.fromkeys(resolved))
    if not resolved:
        raise ValueError("materials list is empty")
    out = _out(ctx, "01_materials")
    result = analyze_materials(resolved, out / "frames",
                               parallel=int(clean.get("parallel", 2)))

    ledger = LicenseLedger()
    for prof in result["materials"]:
        record = build_record(prof["source"], prof.get("provided_metadata") or {},
                              kind="video")
        ledger.add(record)
        prof["license"] = record.to_dict()
    analyzed = {p["source"] for p in result["materials"]}
    analysis_errors = list(result["errors"])
    for path in resolved:
        if path not in analyzed:
            record = build_record(path, {"license_status": "UNKNOWN"}, kind="video")
            record.warnings.append("material could not be analyzed; excluded from the cut")
            ledger.add(record)
    for err in analysis_errors:
        record = ledger.for_path(err["source"])
        if record and "analysis failed" not in " ".join(record.warnings):
            record.warnings.append(f"analysis failed: {err['error'][:160]}")

    catalog: list[dict] = []
    excluded: dict[str, dict] = {}
    semantic_map: dict[str, dict] = {}
    semantics_cfg = clean.get("semantics") or {}
    provider = None
    if semantics_cfg.get("enabled", True):
        provider = (getattr(ctx, "extras", {}) or {}).get("vision_provider")
        if provider is None and getattr(ctx, "router", None) is not None \
                and os.environ.get("KSK_VISION_ENABLED") == "1":
            from .semantics import RouterVisionProvider
            provider = RouterVisionProvider(ctx.router)
    for prof in result["materials"]:
        prof["semantics"] = analyze_semantics(
            prof, provider=provider, hint=clean.get("goal") or "")
        stem = Path(prof["source"]).stem
        for sid, entry in (prof["semantics"].get("shots") or {}).items():
            semantic_map[sid] = entry
            semantic_map[f"{stem}:{sid}"] = entry
    for shot in public_shot_catalog(result["materials"]):
        shot["semantic"] = semantic_map.get(shot["shot_id"]) or {
            "status": "UNOBSERVED", "reason": "not analyzed"}
        record = ledger.for_path(shot["source"]) or build_record(shot["source"], {})
        draft = decide(record, Use.DRAFT)
        publish = decide(record, Use.PUBLISH)
        shot["rights"] = {
            "status": record.status.value,
            "asset_id": record.asset_id,
            "draft_allowed": draft["allowed"],
            "publish_blocked": not publish["allowed"],
            "blocking": publish["blocking"],
        }
        if not draft["allowed"]:
            excluded.setdefault(record.asset_id, {
                "source": shot["source"], "name": record.name,
                "status": record.status.value, "blocking": draft["blocking"],
            })
            continue
        catalog.append(shot)

    gap = None
    if not catalog:
        gap = {
            "schema": "asset-gap-report-v1",
            "reason": "授权筛选后没有可用镜头" if result["materials"] else "没有可分析的素材",
            "excluded_assets": list(excluded.values()),
            "analysis_errors": analysis_errors,
            "beats_preserved": True,
            "next_action": "补充有明确授权（USER_OWNED/AUTHORIZED/CC0）的素材后 resume",
        }
    report = {
        "schema": "material-ingest-report-v3",
        "materials": result["materials"],
        "catalog": catalog,
        "license_ledger": ledger.to_dict(),
        "excluded_assets": list(excluded.values()),
        "analysis_errors": analysis_errors,
        "replacements": replaced,
        "ignored_policy_inputs": ignored_policy,
        "gap": gap,
        "summary": {
            "files": len(result["materials"]),
            "failed_files": len(analysis_errors),
            "shots": len(catalog),
            "excluded_assets": len(excluded),
            "total_duration": result["total_duration"],
            "scene_methods": sorted({m["scene_detection"] for m in result["materials"]}),
            "license_counts": ledger.summary()["counts"],
            "semantics": [semantics_summary(p.get("semantics") or {})
                          for p in result["materials"]],
        },
    }
    path = _write_json(report, out / "materials.json")
    ledger.save(out / "asset_ledger.json")
    return {
        "profiles": result["materials"],
        "catalog": catalog,
        "summary": report["summary"],
        "report_path": path,
        "license_ledger": ledger.to_dict(),
        "excluded_assets": list(excluded.values()),
        "analysis_errors": analysis_errors,
        "replacements": replaced,
        "ignored_policy_inputs": ignored_policy,
        "gap": gap,
        "semantics": [semantics_summary(p.get("semantics") or {})
                      for p in result["materials"]],
    }


def story_brief_cap(input_data: dict, ctx) -> dict:
    profiles = input_data["profiles"]
    # The rights-filtered catalog is authoritative.  Only fall back to the raw
    # profile list when the caller did not pass a catalog at all; an explicitly
    # empty catalog means "nothing cleared" and must stay empty.
    if "catalog" in input_data:
        catalog = input_data.get("catalog") or []
    else:
        catalog = public_shot_catalog(profiles)
    brief = build_story_brief(
        input_data["goal"],
        video_type=input_data.get("video_type"),
        duration=float(input_data.get("duration", 30)),
        audience=input_data.get("audience", ""),
        style=input_data.get("style", ""),
        platform=input_data.get("platform", ""),
        script=input_data.get("script", ""),
        aspect=input_data.get("aspect", ""),
        material_catalog=catalog,
        router=getattr(ctx, "router", None),
        workflow_id=ctx.workflow_id,
        task_id=ctx.task_id,
    )
    out = _out(ctx, "02_story")
    path = _write_json(brief, out / "story_brief.json")
    (out / "story_brief.md").write_text(_brief_md(brief), encoding="utf-8")
    return {"brief": brief, "catalog": catalog, "brief_path": path}


def _brief_md(brief: dict) -> str:
    lines = [f"# Story Brief — {brief.get('video_type')}", "",
             f"- 主题：{brief.get('theme')}",
             f"- 核心表达：{brief.get('core_message')}",
             f"- 结构：{brief.get('narrative_structure')}",
             f"- 目标时长：{brief.get('target_duration')}s",
             f"- 情绪曲线：{' → '.join(brief.get('emotional_arc', []))}", "",
             "| 节点 | 目的 | 观众问题 | 为什么看 | 连接 | 情绪 | 目标时长 | 画面要求 | 声音 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for b in brief.get("beats", []):
        lines.append(
            f"| {b['stage']} | {b['purpose']} | {b['audience_question']} | {b['why_watch']} | "
            f"{b['connection']} | {b['desired_emotion']} | {b['target_duration']}s | "
            f"{json.dumps(b['required_visual'], ensure_ascii=False)} | {b['required_audio']} |"
        )
    return "\n".join(lines) + "\n"


def shot_select_cap(input_data: dict, ctx) -> dict:
    catalog = input_data.get("catalog") or []
    selection = select_shots(
        catalog, input_data["brief"], input_data["goal"],
        exclusions=input_data.get("exclusions") or [],
        max_reuse=int(input_data.get("max_reuse", 1)),
    )
    out = _out(ctx, "03_selection")
    path = _write_json(selection, out / "shot_selection.json")
    gap = None
    if not selection.get("segments"):
        gap = {
            "schema": "asset-gap-report-v1",
            "reason": "no shot available for any beat",
            "catalog_size": len(catalog),
            "beat_issues": selection.get("feasibility", {}).get("issues", []),
            "next_action": "add cleared material or relax the target duration",
        }
        _write_json(gap, out / "asset_gap.json")
    return {"selection": selection, "selection_path": path, "gap": gap}


def storyboard_cap(input_data: dict, ctx) -> dict:
    selection = input_data["selection"]
    brief = input_data["brief"]
    plan_only = not selection.get("segments")
    storyboard = build_storyboard(selection, brief)
    aspect = input_data.get("aspect") or brief.get("aspect") or "9:16"
    w, h = aspect_size(aspect)
    edl = build_edl(selection, storyboard, brief, width=int(input_data.get("width", w)),
                    height=int(input_data.get("height", h)),
                    fps=int(input_data.get("fps", 30)),
                    grade=input_data.get("grade", "none"),
                    fit=input_data.get("fit", "blur_pad"),
                    bgm=input_data.get("bgm") or {},
                    fade_out=float(input_data.get("fade_out", 1.5)),
                    beat_grid=input_data.get("beat_grid") or [],
                    plan_only=plan_only)
    if not plan_only and not edl["validation"]["ok"]:
        raise RuntimeError(f"EDL validation failed: {edl['validation']['issues']}")
    out = _out(ctx, "04_storyboard")
    sp = write_storyboard(storyboard, out / "storyboard.json")
    ep = write_edl(edl, out / "edl.json")
    (out / "storyboard.md").write_text(storyboard["markdown"], encoding="utf-8")
    return {"storyboard": storyboard, "edl": edl, "storyboard_path": str(sp),
            "edl_path": str(ep), "plan_only": plan_only}


def rough_cut_cap(input_data: dict, ctx) -> dict:
    brief = input_data["brief"]
    catalog = input_data["catalog"]
    goal = input_data["goal"]
    selection = input_data["selection"]
    storyboard = input_data["storyboard"]
    edl = input_data["edl"]
    revisions = int(input_data.get("revisions", 2))
    out_dir = _out(ctx, "05_rough")
    if edl.get("mode") == "plan_only" or not edl.get("segments"):
        gap = dict(input_data.get("gap") or {})
        gap.update({
            "schema": "asset-gap-report-v1",
            "reason": gap.get("reason") or "没有通过授权筛选的可用镜头",
            "story_brief": {"theme": brief.get("theme"),
                            "core_message": brief.get("core_message"),
                            "beats": [{"id": b["id"], "stage": b["stage"],
                                       "target_duration": b["target_duration"]}
                                      for b in brief.get("beats", [])]},
            "storyboard_rows": len(storyboard.get("rows", [])),
            "edl_segments": len(edl.get("segments", [])),
            "edl_path": input_data.get("edl_path") or "",
            "material_plan_preserved": True,
        })
        gap_path = _write_json(gap, out_dir / "asset_gap_report.json")
        return {
            "approved": False, "gap": True, "gap_report": gap_path,
            "edl": edl, "storyboard": storyboard, "selection": selection,
            "continuity": {"checks": [], "counts": {}},
            "editorial_qc": None, "rough_video": None, "contact_sheet": None,
            "attempts": 0,
            "gate": {"ok": False, "hard_gates": [gap.get("reason", "material gap")]},
            "edl_path": gap.get("edl_path") or "",
        }
    attempts = []
    exclusions: list[str] = []
    final_bundle = None
    for attempt in range(revisions + 1):
        rough_path = out_dir / f"rough_v{attempt + 1}.mp4"
        report = render_rough_cut(edl, rough_path, out_dir / f"work_v{attempt + 1}")
        continuity = check_continuity(edl["segments"], brief, catalog)
        editorial = score_editorial(edl, storyboard, selection, brief, continuity,
                                     technical_qc=None, materials=input_data.get("profiles"))
        core = sum(d["score"] for d in editorial["dimensions"] if d["max"] <= 25)  # narrative+relevance+continuity
        core += next((d["score"] for d in editorial["dimensions"] if d["name"] == "节奏"), 0)
        hard = editorial["hard_gates"]["failed"]
        # Rights/technical/render gates cannot be fixed by re-selecting shots.
        unfixable = [r for r in editorial["hard_gates"]["reasons"]
                     if any(k in r for k in ("授权", "技术", "渲染"))]
        gate = {
            "attempt": attempt + 1, "core_score": round(core, 1), "core_max": CORE_MAX,
            "pass_line": CORE_PASS, "ok": (not hard and core >= CORE_PASS),
            "hard_gates": editorial["hard_gates"]["reasons"],
            "unfixable": unfixable,
        }
        attempts.append({
            "attempt": attempt + 1, "rough_video": str(rough_path),
            "contact_sheet": report.get("contact_sheet"),
            "continuity": continuity, "editorial": editorial, "gate": gate,
            "edl_segments": len(edl["segments"]),
        })
        final_bundle = {
            "rough_video": str(rough_path), "contact_sheet": report.get("contact_sheet"),
            "render_report": report, "continuity": continuity, "editorial_qc": editorial,
            "gate": gate, "edl": edl, "storyboard": storyboard, "selection": selection,
        }
        if gate["ok"] or unfixable or attempt >= revisions:
            break
        # Re-plan: drop the weakest shot(s), rebuild storyboard + EDL.
        ranked = sorted(selection.get("segments", []), key=lambda s: float(s.get("score") or 0))
        for seg in ranked[:2]:
            if seg["shot_id"] not in exclusions:
                exclusions.append(seg["shot_id"])
        max_reuse = 2 if attempt >= 1 else 1
        new_selection = select_shots(catalog, brief, goal, exclusions=exclusions,
                                     max_reuse=max_reuse)
        if not new_selection.get("segments"):
            break
        new_storyboard = build_storyboard(new_selection, brief)
        new_edl = build_edl(new_selection, new_storyboard, brief,
                            width=edl["width"], height=edl["height"], fps=edl["fps"],
                            grade=edl.get("grade", "none"), fit=edl.get("fit", "blur_pad"),
                            bgm=edl.get("bgm") or {}, fade_out=float(edl.get("fade_out", 1.5)))
        if not new_edl["validation"]["ok"]:
            break
        selection, storyboard, edl = new_selection, new_storyboard, new_edl

    # Persist the EDL actually approved by the rough gate.
    final_edl_path = write_edl(final_bundle["edl"], out_dir / "edl_approved.json")
    final_storyboard_path = write_storyboard(final_bundle["storyboard"],
                                             out_dir / "storyboard_approved.json")
    summary = {
        "schema": "rough-cut-report-v2",
        "attempts": attempts,
        "approved": final_bundle["gate"]["ok"],
        "final_gate": final_bundle["gate"],
        "edl_path": str(final_edl_path),
        "storyboard_path": str(final_storyboard_path),
        "rough_video": final_bundle["rough_video"],
        "contact_sheet": final_bundle["contact_sheet"],
    }
    report_path = _write_json(summary, out_dir / "rough_cut_report.json")
    if not final_bundle["gate"]["ok"]:
        raise RenderError(
            f"rough-cut editorial gate failed after {len(attempts)} attempt(s): "
            f"{final_bundle['gate']}"
        )
    return {
        "approved": True,
        "edl": final_bundle["edl"],
        "storyboard": final_bundle["storyboard"],
        "selection": final_bundle["selection"],
        "continuity": final_bundle["continuity"],
        "editorial_qc": final_bundle["editorial_qc"],
        "gate": final_bundle["gate"],
        "rough_video": final_bundle["rough_video"],
        "contact_sheet": final_bundle["contact_sheet"],
        "attempts": len(attempts),
        "report_path": report_path,
        "edl_path": str(final_edl_path),
        "storyboard_path": str(final_storyboard_path),
    }


def final_render_cap(input_data: dict, ctx) -> dict:
    edl = input_data["edl"]
    if edl.get("mode") == "plan_only" or not edl.get("segments"):
        raise CapabilityBlocked(
            "素材缺口：没有通过授权/分析的可渲染镜头；"
            "Story Brief、Storyboard 与 EDL 已保留，补齐有授权素材后 resume 即可"
        )
    validation = validate_edl(edl)
    if not validation["ok"]:
        raise RuntimeError(f"refusing to render invalid EDL: {validation['issues']}")
    out = _out(ctx, "06_final")
    video = out / input_data.get("filename", "final.mp4")
    report = render_final(edl, video, out / "work")
    match = compare_render_to_edl(edl, report)
    if not match["ok"]:
        raise RenderError(f"render/EDL mismatch: {match['issues']}")
    report["edl_match"] = match
    rp = _write_json(report, out / "render_report.json")
    return {"video": str(video), "render_report": report, "render_report_path": rp,
            "edl": edl}


def technical_qc_cap(input_data: dict, ctx) -> dict:
    out = _out(ctx, "07_qc")
    qc = technical_qc(input_data["video"], out,
                      plan_json=input_data.get("plan_json"),
                      max_freeze=float(input_data.get("max_freeze", 0.0)))
    path = _write_json(qc, out / "technical_qc.json")
    return {"technical_qc": qc, "technical_qc_path": path,
            "verdict": qc.get("verdict")}


def editorial_qc_cap(input_data: dict, ctx) -> dict:
    qc = score_editorial(
        input_data["edl"], input_data["storyboard"], input_data["selection"],
        input_data["brief"], input_data.get("continuity") or {"checks": [], "counts": {}},
        technical_qc=input_data.get("technical_qc"),
        materials=input_data.get("profiles"),
        render_report=input_data.get("render_report"),
    )
    out = _out(ctx, "08_editorial")
    jp = _write_json(qc, out / "editorial_qc.json")
    mp = out / "editorial_qc.md"
    mp.write_text(editorial_markdown(qc), encoding="utf-8")
    return {"editorial_qc": qc, "editorial_qc_path": jp,
            "editorial_qc_md": str(mp), "verdict": qc["verdict"],
            "score": qc["total_score"], "delivery_approved": qc["delivery_approved"]}


def package_cap(input_data: dict, ctx) -> dict:
    out = _out(ctx, "09_delivery")
    video = Path(input_data["video"])
    files = [Path(input_data["video"])]
    for key in ("storyboard_path", "edl_path", "rough_video", "contact_sheet"):
        if input_data.get(key):
            files.append(Path(input_data[key]))
    manifest = {
        "schema": "delivery-manifest-v2",
        "workflow_id": ctx.workflow_id,
        "video": str(video),
        "video_bytes": video.stat().st_size if video.exists() else 0,
        "video_sha256": _sha256(video) if video.exists() else None,
        "files": [{"path": str(p), "bytes": p.stat().st_size if p.exists() else 0,
                   "sha256": _sha256(p) if p.exists() else None} for p in files if p.exists()],
        "technical_verdict": (input_data.get("technical_qc") or {}).get("verdict"),
        "editorial_verdict": (input_data.get("editorial_qc") or {}).get("verdict"),
        "editorial_score": (input_data.get("editorial_qc") or {}).get("total_score"),
        "delivery_approved": bool((input_data.get("editorial_qc") or {}).get("delivery_approved")),
        "model_stats": ctx.store.model_stats(ctx.workflow_id),
        "rights": {
            "summary": (input_data.get("license_ledger") or {}).get("summary"),
            "excluded_assets": input_data.get("excluded_assets") or [],
            "publish_status": "需要 video.publish_check 通过后才可公开发布",
        },
        "human_review_required": True,
    }
    mp = _write_json(manifest, out / "delivery_manifest.json")
    report = _delivery_md(manifest, input_data)
    rp = out / "DELIVERY_REPORT.md"
    rp.write_text(report, encoding="utf-8")
    return {"manifest": manifest, "manifest_path": mp, "report_path": str(rp)}


def music_analyze_cap(input_data: dict, ctx) -> dict:
    clean, ignored_policy = strip_policy_overrides(input_data)
    music = clean.get("music") or {}
    if isinstance(music, str):
        music = {"path": music}
    path = str(music.get("path") or "").strip()
    out = _out(ctx, "10_music")
    if not path:
        report = {"schema": "music-analysis-v1", "ok": False,
                  "reason": "no music supplied", "beat_grid": [], "edl_bgm": {}}
        p = _write_json(report, out / "music_analysis.json")
        return {"ok": False, "music": report, "license": None, "publish_decision": None,
                "beat_grid": [], "edl_bgm": {}, "report_path": p,
                "ignored_policy_inputs": ignored_policy}
    resolved = str(Path(path).expanduser().resolve())
    metadata: dict = {}
    registry_entry = _bgm_registry_entry(resolved)
    if registry_entry:
        metadata.update(registry_entry)
    metadata.update({k: v for k, v in music.items() if k != "path"})
    metadata.update(metadata_from_sidecar(resolved))
    record = build_record(resolved, metadata, kind="audio")
    analysis = analyze_music(resolved) if Path(resolved).exists() else {
        "schema": "music-analysis-v1", "ok": False, "reason": "file not found",
        "beat_grid": []}
    decision = decide(record, Use.PUBLISH)
    edl_bgm = {}
    if decision["allowed"] and analysis.get("ok"):
        edl_bgm = {"path": resolved,
                   "gain_db": float(music.get("gain_db", -14)),
                   "ducking": music.get("ducking") or {},
                   "license_status": record.status.value,
                   "tempo_bpm": analysis.get("tempo_bpm")}
    report = {
        "schema": "music-analysis-report-v1",
        "ok": bool(analysis.get("ok")),
        "music": analysis,
        "license": record.to_dict(),
        "publish_decision": decision,
        "included_in_cut": bool(edl_bgm),
        "withheld_reason": "" if edl_bgm else (
            "授权不足：仅保留节拍/情绪分析，不混入公开发布成片"),
        "beat_grid": analysis.get("beat_grid") or [],
        "edl_bgm": edl_bgm,
        "ignored_policy_inputs": ignored_policy,
    }
    p = _write_json(report, out / "music_analysis.json")
    return {**report, "report_path": p, "path": resolved}


def publisher_cap(input_data: dict, ctx) -> dict:
    clean, ignored_policy = strip_policy_overrides(input_data)
    edl = clean.get("edl") or {}
    ledger = LicenseLedger.from_dict(clean.get("license_ledger") or {})
    report = check_publish(
        edl, ledger,
        music_report=clean.get("music") or None,
        platform=str(clean.get("platform") or ""),
        monetized=bool(clean.get("monetized")),
    )
    out = _out(ctx, "11_publish")
    jp = _write_json(report, out / "publish_check.json")
    mp = out / "PUBLISH_CHECK.md"
    mp.write_text(publish_markdown(report), encoding="utf-8")
    return {**report, "report_path": jp, "markdown_path": str(mp),
            "ignored_policy_inputs": ignored_policy}


def review_revise_cap(input_data: dict, ctx) -> dict:
    selection = input_data["selection"]
    brief = input_data["brief"]
    catalog = input_data.get("catalog") or []
    edl = input_data["edl"]
    revised = apply_review(selection, brief, catalog, input_data.get("review") or {},
                           target_duration=brief.get("target_duration"))
    applied = int((revised.get("review") or {}).get("applied") or 0)
    out = _out(ctx, "06_revision")
    if not applied:
        return {"applied": 0, "revised": False, "selection": selection,
                "edl": edl, "storyboard": input_data.get("storyboard") or {},
                "storyboard_path": input_data.get("storyboard_path") or "",
                "edl_path": input_data.get("edl_path") or "",
                "changelog": [], "ignored": (revised.get("review") or {}).get("ignored", [])}
    storyboard = build_storyboard(revised, brief)
    new_edl = build_edl(
        revised, storyboard, brief,
        width=int(edl.get("width", 1080)), height=int(edl.get("height", 1920)),
        fps=int(edl.get("fps", 30)), grade=edl.get("grade", "none"),
        fit=edl.get("fit", "blur_pad"), bgm=edl.get("bgm") or {},
        fade_out=float(edl.get("fade_out", 1.5)),
        beat_grid=input_data.get("beat_grid") or [],
    )
    if not new_edl["validation"]["ok"]:
        return {"applied": 0, "revised": False, "selection": selection, "edl": edl,
                "storyboard": input_data.get("storyboard") or {},
                "storyboard_path": input_data.get("storyboard_path") or "",
                "edl_path": input_data.get("edl_path") or "",
                "changelog": (revised.get("review") or {}).get("changes", []),
                "rejected": new_edl["validation"]["issues"]}
    sp = write_storyboard(storyboard, out / "storyboard_revised.json")
    ep = write_edl(new_edl, out / "edl_revised.json")
    return {"applied": applied, "revised": True, "selection": revised,
            "edl": new_edl, "storyboard": storyboard,
            "changelog": (revised.get("review") or {}).get("changes", []),
            "ignored": (revised.get("review") or {}).get("ignored", []),
            "changes": (revised.get("review") or {}).get("changes", []),
            "storyboard_path": str(sp), "edl_path": str(ep)}


def _bgm_registry_entry(path: str) -> dict:
    """Look up a track in 03_video/assets/BGM_LICENSES.json (path or sha256)."""
    from ..config import ROOT
    registry = ROOT / "03_video" / "assets" / "BGM_LICENSES.json"
    if not registry.exists():
        return {}
    try:
        data = json.loads(registry.read_text(encoding="utf-8"))
    except Exception:
        return {}
    digest = _sha256(Path(path)) if Path(path).exists() else ""
    for entry in data.get("bgm") or []:
        same_path = str(Path(str(entry.get("path", ""))).expanduser()) == path
        same_hash = bool(digest and entry.get("sha256") == digest)
        if same_path or same_hash:
            return {k: entry.get(k) for k in
                    ("license", "source", "attribution", "downloaded_at", "name", "usage")
                    if entry.get(k) is not None}
    return {}


def _delivery_md(manifest: dict, data: dict) -> str:
    tq = data.get("technical_qc") or {}
    eq = data.get("editorial_qc") or {}
    gate = data.get("rough_gate") or {}
    lines = ["# 视频交付报告", "",
             f"- 工作流：`{manifest['workflow_id']}`",
             f"- 成片：`{manifest['video']}`（{manifest['video_bytes']} bytes）",
             f"- SHA256：`{manifest['video_sha256']}`",
             f"- 技术 QC：**{tq.get('verdict')}**",
             f"- Editorial QC：**{eq.get('verdict')} / {eq.get('total_score')} 分**",
             f"- 粗剪门禁：{'通过' if gate.get('ok') else '未通过'}（核心 {gate.get('core_score')}/{gate.get('core_max')}）",
             f"- 可交付：{'是' if manifest['delivery_approved'] else '否'}（仍需人工复核）", "",
             "## 产物"]
    for f in manifest["files"]:
        lines.append(f"- {f['path']}（{f['bytes']} bytes）")
    lines += ["", "## 模型与费用",
              f"- 调用次数：{manifest['model_stats']['calls']}",
              f"- Token：{manifest['model_stats']['prompt_tokens']} in / "
              f"{manifest['model_stats']['completion_tokens']} out",
              f"- 费用：${manifest['model_stats']['cost_usd']}", "",
             "## 素材授权",
             f"- 台账摘要：{json.dumps((manifest.get('rights') or {}).get('summary'), ensure_ascii=False)}",
             f"- 授权排除素材：{len((manifest.get('rights') or {}).get('excluded_assets') or [])}",
             f"- 发布状态：{(manifest.get('rights') or {}).get('publish_status', '未检查')}", "",
             "> 自动评分不是人类审美判断；发布前必须人工看片，并通过 publish_check 授权检查。"]
    return "\n".join(lines) + "\n"
