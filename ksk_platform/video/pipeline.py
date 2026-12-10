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
from pathlib import Path
from typing import Any

from .continuity import check_continuity
from .editorial_qc import editorial_markdown, score_editorial
from .materials import analyze_materials, public_shot_catalog
from .render import (RenderError, render_final, render_rough_cut, technical_qc)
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
    materials = input_data.get("materials") or []
    if isinstance(materials, str):
        materials = [materials]
    materials = [str(Path(m).expanduser().resolve()) for m in materials]
    if not materials:
        raise ValueError("materials list is empty")
    out = _out(ctx, "01_materials")
    result = analyze_materials(materials, out / "frames", parallel=int(input_data.get("parallel", 2)))
    if not result["ok"]:
        raise RuntimeError(f"material analysis failed: {result['errors']}")
    catalog = public_shot_catalog(result["materials"])
    for shot in catalog:
        # carry provided license/tags downward for the rights gate
        src = shot["source"]
        prof = next((m for m in result["materials"] if m["source"] == src), None)
        if prof:
            shot["provided_metadata"] = prof.get("provided_metadata", {})
    report = {
        "schema": "material-ingest-report-v2",
        "materials": result["materials"],
        "catalog": catalog,
        "summary": {
            "files": len(result["materials"]),
            "shots": len(catalog),
            "total_duration": result["total_duration"],
            "scene_methods": sorted({m["scene_detection"] for m in result["materials"]}),
        },
    }
    path = _write_json(report, out / "materials.json")
    return {
        "profiles": result["materials"],
        "catalog": catalog,
        "summary": report["summary"],
        "report_path": path,
    }


def story_brief_cap(input_data: dict, ctx) -> dict:
    profiles = input_data["profiles"]
    catalog = input_data.get("catalog") or public_shot_catalog(profiles)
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
    selection = select_shots(
        input_data["catalog"], input_data["brief"], input_data["goal"],
        exclusions=input_data.get("exclusions") or [],
        max_reuse=int(input_data.get("max_reuse", 1)),
    )
    out = _out(ctx, "03_selection")
    path = _write_json(selection, out / "shot_selection.json")
    return {"selection": selection, "selection_path": path}


def storyboard_cap(input_data: dict, ctx) -> dict:
    selection = input_data["selection"]
    brief = input_data["brief"]
    if not selection.get("segments"):
        raise RuntimeError("shot selection produced no segments; cannot build storyboard")
    storyboard = build_storyboard(selection, brief)
    aspect = input_data.get("aspect") or brief.get("aspect") or "9:16"
    w, h = aspect_size(aspect)
    edl = build_edl(selection, storyboard, brief, width=int(input_data.get("width", w)),
                    height=int(input_data.get("height", h)),
                    fps=int(input_data.get("fps", 30)),
                    grade=input_data.get("grade", "none"),
                    fit=input_data.get("fit", "blur_pad"),
                    bgm=input_data.get("bgm") or {},
                    fade_out=float(input_data.get("fade_out", 1.5)))
    if not edl["validation"]["ok"]:
        raise RuntimeError(f"EDL validation failed: {edl['validation']['issues']}")
    out = _out(ctx, "04_storyboard")
    sp = write_storyboard(storyboard, out / "storyboard.json")
    ep = write_edl(edl, out / "edl.json")
    (out / "storyboard.md").write_text(storyboard["markdown"], encoding="utf-8")
    return {"storyboard": storyboard, "edl": edl, "storyboard_path": str(sp), "edl_path": str(ep)}


def rough_cut_cap(input_data: dict, ctx) -> dict:
    brief = input_data["brief"]
    catalog = input_data["catalog"]
    goal = input_data["goal"]
    selection = input_data["selection"]
    storyboard = input_data["storyboard"]
    edl = input_data["edl"]
    revisions = int(input_data.get("revisions", 2))
    out_dir = _out(ctx, "05_rough")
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
        "human_review_required": True,
    }
    mp = _write_json(manifest, out / "delivery_manifest.json")
    report = _delivery_md(manifest, input_data)
    rp = out / "DELIVERY_REPORT.md"
    rp.write_text(report, encoding="utf-8")
    return {"manifest": manifest, "manifest_path": mp, "report_path": str(rp)}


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
              "> 自动评分不是人类审美判断；发布前必须人工看片并确认素材授权。"]
    return "\n".join(lines) + "\n"
