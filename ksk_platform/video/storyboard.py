"""Storyboard and executable EDL.

The EDL is the contract between planning and rendering: every segment carries
source range, timeline range, story beat, role, reason, audio, subtitle, score
and evidence.  The renderer consumes the same segment list, so what was planned
is what is exported.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ASPECTS = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
    "3:4": (1080, 1440),
}


def aspect_size(aspect: str) -> tuple[int, int]:
    if aspect in ASPECTS:
        return ASPECTS[aspect]
    if ":" in aspect:
        try:
            a, b = aspect.split(":", 1)
            a, b = int(a), int(b)
            if a == 9:
                return 1080, 1920
            if a > b:
                return 1920, 1080
            return 1080, 1080
        except Exception:
            pass
    return 1080, 1920


def build_storyboard(selection: dict, brief: dict) -> dict:
    rows = []
    for seg in selection.get("segments", []):
        rows.append({
            "segment_id": seg["segment_id"],
            "timeline_in": seg["timeline_in"],
            "timeline_out": seg["timeline_out"],
            "duration": seg["duration"],
            "story_beat": seg["beat_id"],
            "stage": seg["beat_stage"],
            "shot_content": _shot_content(seg),
            "function": seg["shot_role"],
            "audio": seg["audio_source"],
            "subtitle": seg.get("subtitle", ""),
            "transition": seg.get("transition", "cut"),
            "reason": "；".join(seg.get("reasons", [])),
            "score": seg.get("score"),
            "evidence": seg.get("evidence", {}),
            "source": seg["source"],
            "source_in": seg["source_in"],
            "source_out": seg["source_out"],
        })
    return {
        "schema": "storyboard-v2",
        "target_duration": brief.get("target_duration"),
        "total_duration": round(sum(r["duration"] for r in rows), 3),
        "rows": rows,
        "markdown": markdown_table(rows),
    }


def _shot_content(seg: dict) -> str:
    ev = seg.get("evidence") or {}
    bits = []
    if ev.get("shot_scale") and ev["shot_scale"] != "UNKNOWN":
        bits.append(f"景别{ev['shot_scale']}")
    if ev.get("motion"):
        bits.append(f"运动{ev['motion']}")
    if ev.get("brightness") is not None:
        bits.append(f"亮度{float(ev['brightness']):.2f}")
    if not bits:
        bits.append("画面语义 UNKNOWN")
    return f"{Path(seg['source']).name} [{seg['source_in']:.2f}-{seg['source_out']:.2f}] " + "，".join(bits)


def markdown_table(rows: list[dict]) -> str:
    lines = ["| 时间 | 故事阶段 | 镜头内容 | 功能 | 声音 | 理由 |",
             "|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(
            f"| {r['timeline_in']:.2f}-{r['timeline_out']:.2f}s | {r['stage']} | "
            f"{r['shot_content']} | {r['function']} | {r['audio']} | {r['reason'][:120]} |"
        )
    return "\n".join(lines)


def build_edl(selection: dict, storyboard: dict, brief: dict, *,
              width: int = 1080, height: int = 1920, fps: int = 30,
              grade: str = "none", fit: str = "blur_pad",
              bgm: dict | None = None, fade_out: float = 1.5,
              beat_grid: list[float] | None = None,
              plan_only: bool = False) -> dict:
    segments = []
    for seg, row in zip(selection.get("segments", []), storyboard.get("rows", [])):
        segments.append({
            "segment_id": seg["segment_id"],
            "shot_id": seg["shot_id"],
            "source_file": seg["source"],
            "source_in": round(float(seg["source_in"]), 3),
            "source_out": round(float(seg["source_out"]), 3),
            "timeline_in": round(float(seg["timeline_in"]), 3),
            "timeline_out": round(float(seg["timeline_out"]), 3),
            "duration": round(float(seg["duration"]), 3),
            "story_beat": seg["beat_id"],
            "shot_role": seg["shot_role"],
            "reason": "；".join(seg.get("reasons", [])),
            "transition": seg.get("transition", "cut"),
            "audio_source": seg.get("audio_source", "source"),
            "subtitle": seg.get("subtitle", ""),
            "score": seg.get("score"),
            "evidence": seg.get("evidence", {}),
            # renderer fields
            "src": seg["source"],
            "start": round(float(seg["source_in"]), 3),
            "dur": round(float(seg["duration"]), 3),
            "label": f"{seg['segment_id']}-{seg['beat_stage']}",
        })
    target = float(brief.get("target_duration") or 0)
    snap = {"applied": False, "reason": "no beat grid supplied"}
    if beat_grid and len(segments) > 1:
        snap = _snap_cuts_to_beats(segments, beat_grid, target)
    edl = {
        "schema": "director-edl-v2",
        "mode": "plan_only" if plan_only else "edit",
        "target_duration": brief.get("target_duration"),
        "width": width,
        "height": height,
        "fps": fps,
        "grade": grade,
        "fit": fit,
        "fade_out": fade_out,
        "bgm": bgm or {},
        "beat_snap": snap,
        "segments": segments,
    }
    edl["validation"] = validate_edl(edl)
    return edl


def _snap_cuts_to_beats(segments: list[dict], beat_grid: list[float],
                        target: float) -> dict:
    """Move cuts to the nearest musical beat without breaking the total length."""
    grid = sorted(float(b) for b in beat_grid if float(b) > 0)
    if not grid:
        return {"applied": False, "reason": "empty beat grid"}
    cursor, snapped = 0.0, 0
    for i, seg in enumerate(segments):
        dur = float(seg["dur"])
        end = cursor + dur
        nearest = min(grid, key=lambda b: abs(b - end))
        if 0.001 < abs(nearest - end) <= 0.18:
            new_dur = max(0.5, dur + (nearest - end))
            if abs(new_dur - dur) > 0.001:
                seg["dur"] = round(new_dur, 3)
                seg["duration"] = round(new_dur, 3)
                seg["source_out"] = round(float(seg["source_in"]) + new_dur, 3)
                snapped += 1
        cursor = round(cursor + float(seg["dur"]), 3)
    if target and segments:
        delta = round(target - cursor, 3)
        if abs(delta) > 0.001:
            last = segments[-1]
            new_dur = float(last["dur"]) + delta
            if new_dur >= 0.5:
                last["dur"] = round(new_dur, 3)
                last["duration"] = round(new_dur, 3)
                last["source_out"] = round(float(last["source_in"]) + new_dur, 3)
                cursor = target
    cursor = 0.0
    for seg in segments:
        seg["timeline_in"] = round(cursor, 3)
        seg["timeline_out"] = round(cursor + float(seg["dur"]), 3)
        cursor = round(cursor + float(seg["dur"]), 3)
    drift = abs(cursor - target) if target else 0.0
    if target and drift > 0.6:
        return {"applied": False, "reason": f"snap drift {drift:.2f}s would break duration",
                "snapped": snapped, "grid": len(grid)}
    return {"applied": snapped > 0, "snapped": snapped, "grid": len(grid),
            "total_duration": round(cursor, 3)}


def montage_view(edl: dict) -> dict:
    """The exact JSON shape consumed by 02_video/scripts/montage_edit.py."""
    return {
        "width": edl["width"], "height": edl["height"], "fps": edl["fps"],
        "grade": edl.get("grade", "none"), "fit": edl.get("fit", "blur_pad"),
        "fade_out": edl.get("fade_out", 1.5), "bgm": edl.get("bgm", {}),
        "segments": [
            {"src": s["source_file"], "start": s["source_in"], "dur": s["dur"],
             "label": s["label"]}
            for s in edl["segments"]
        ],
    }


def validate_edl(edl: dict) -> dict:
    issues = []
    segs = edl.get("segments") or []
    if not segs:
        issues.append("EDL has no segments")
    required = ("source_file", "source_in", "source_out", "timeline_in", "timeline_out",
                "story_beat", "shot_role", "reason", "transition", "audio_source",
                "subtitle", "score", "evidence")
    cursor = 0.0
    total = 0.0
    for i, seg in enumerate(segs):
        missing = [k for k in required if k not in seg]
        if missing:
            issues.append(f"{seg.get('segment_id', i)} missing {missing}")
        if not Path(seg.get("source_file", "")).exists():
            issues.append(f"{seg.get('segment_id', i)} source missing: {seg.get('source_file')}")
        if not (float(seg.get("source_in", -1)) >= 0 and
                float(seg.get("source_out", -1)) > float(seg.get("source_in", 0))):
            issues.append(f"{seg.get('segment_id', i)} invalid source range")
        dur = float(seg.get("duration", 0))
        if dur <= 0:
            issues.append(f"{seg.get('segment_id', i)} non-positive duration")
        if abs(float(seg.get("timeline_in", 0)) - cursor) > 0.05:
            issues.append(f"{seg.get('segment_id', i)} timeline gap/overlap at {cursor:.2f}")
        if not str(seg.get("reason", "")).strip():
            issues.append(f"{seg.get('segment_id', i)} has no selection reason")
        cursor = float(seg.get("timeline_out", cursor))
        total = cursor
    target = float(edl.get("target_duration") or 0)
    if target and abs(total - target) > 0.6:
        issues.append(f"EDL duration {total:.2f}s != target {target:.2f}s")
    return {
        "ok": not issues,
        "issues": issues,
        "plan_only": bool(edl.get("mode") == "plan_only"),
        "segment_count": len(segs),
        "total_duration": round(total, 3),
        "target_duration": target,
    }


def write_edl(edl: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(edl, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def write_storyboard(storyboard: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(storyboard, ensure_ascii=False, indent=2), encoding="utf-8")
    md = p.with_suffix(".md")
    md.write_text(storyboard.get("markdown", ""), encoding="utf-8")
    return p


def compare_render_to_edl(edl: dict, render_report: dict, tolerance: float = 0.35) -> dict:
    """Verify every planned segment exists in the renderer report with its duration."""
    planned = [(s["label"], float(s["dur"])) for s in edl.get("segments", [])]
    actual = [(s.get("label"), float(s.get("actual_dur") or s.get("dur") or 0))
              for s in render_report.get("segments", [])]
    issues = []
    if len(planned) != len(actual):
        issues.append(f"planned {len(planned)} segments but rendered {len(actual)}")
    for (plabel, pdur), (alabel, adur) in zip(planned, actual):
        if plabel != alabel:
            issues.append(f"segment order mismatch: planned {plabel}, rendered {alabel}")
        if abs(pdur - adur) > tolerance:
            issues.append(f"{plabel}: planned {pdur:.2f}s, rendered {adur:.2f}s")
    planned_total = sum(d for _, d in planned)
    actual_total = float(render_report.get("actual_duration") or 0)
    if abs(planned_total - actual_total) > 1.0:
        issues.append(f"total duration planned {planned_total:.2f}s vs {actual_total:.2f}s")
    return {"ok": not issues, "issues": issues,
            "planned_segments": len(planned), "rendered_segments": len(actual)}
