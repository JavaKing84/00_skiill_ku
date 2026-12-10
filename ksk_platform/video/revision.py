"""Apply structured review feedback (e.g. from a GPT review) to a cut.

The editor accepts a machine-readable review instead of a free-form prompt:

    {"issues": [{"segment_id": "SEG003", "action": "replace", "reason": "..."}],
     "global": {"pacing": "faster"}}

Only deterministic actions are executed (remove / replace / trim / extend /
global pacing).  Everything is recorded in a changelog so the revision is
auditable; unknown actions are reported, never silently ignored.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .selector import score_shot, terms

VALID_ACTIONS = {"remove", "replace", "trim", "extend"}


def normalize_review(review) -> dict:
    if isinstance(review, (str, Path)) and str(review).strip():
        path = Path(str(review)).expanduser()
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    if isinstance(review, dict):
        return review
    return {}


def _find(segments: list[dict], ref: dict) -> int | None:
    seg_id = ref.get("segment_id") or ref.get("id")
    if seg_id:
        for i, seg in enumerate(segments):
            if seg["segment_id"] == seg_id:
                return i
    index = ref.get("index")
    if isinstance(index, int):
        pos = index - 1 if index >= 1 else index
        if 0 <= pos < len(segments):
            return pos
    at = ref.get("time") or ref.get("timeline_in")
    if at is not None:
        for i, seg in enumerate(segments):
            if float(seg["timeline_in"]) <= float(at) < float(seg["timeline_out"]):
                return i
    return None


def _replace_segment(seg: dict, brief: dict, catalog: list[dict],
                     used: set[str], reason: str) -> dict | None:
    beat = next((b for b in brief.get("beats", []) if b.get("id") == seg.get("beat_id")), {})
    goal_terms = terms(" ".join(str(brief.get(k, "")) for k in ("theme", "core_message")))
    candidates = []
    for shot in catalog:
        if shot["shot_id"] in used:
            continue
        scores = score_shot(shot, beat, None, {}, goal_terms, remaining=float(seg["duration"]))
        candidates.append((scores["total"], shot, scores))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    total, shot, scores = candidates[0]
    take = min(float(seg["duration"]), float(shot["duration"]))
    if take < 0.5:
        return None
    replaced = copy.deepcopy(seg)
    replaced.update({
        "shot_id": shot["shot_id"],
        "source": shot["source"],
        "source_in": round(float(shot["start"]), 3),
        "source_out": round(float(shot["start"]) + take, 3),
        "duration": round(take, 3),
        "score": total,
        "score_breakdown": scores["breakdown"],
        "evidence": {
            "source_shot": shot["shot_id"],
            "shot_scale": shot.get("shot_scale"),
            "motion": shot.get("motion_label"),
            "brightness": shot.get("brightness"),
            "quality": shot.get("quality_score"),
            "frames": (shot.get("evidence") or {}).get("frames", []),
            "unknowns": shot.get("unknowns", []),
            "review_replacement": True,
        },
        "reasons": [f"审片替换：{reason or '按反馈更换镜头'}", *scores["reasons"][:4]],
    })
    return replaced


def _bounds(catalog: list[dict], shot_id: str) -> tuple[float, float]:
    shot = next((s for s in catalog if s["shot_id"] == shot_id), None)
    if not shot:
        return 0.0, 1e9
    return float(shot["start"]), float(shot["end"])


def apply_review(selection: dict, brief: dict, catalog: list[dict],
                 review, target_duration: float | None = None) -> dict:
    data = normalize_review(review)
    if not data:
        return {"schema": "review-revision-v1", "applied": 0, "changes": [],
                "ignored": ["empty review"], "selection": selection}

    segments = copy.deepcopy(selection.get("segments") or [])
    changes: list[str] = []
    ignored: list[str] = []
    used = {s["shot_id"] for s in segments}

    global_cfg = data.get("global") if isinstance(data.get("global"), dict) else {}
    pacing = str(global_cfg.get("pacing") or "").lower()
    if pacing in ("faster", "slower"):
        factor = 0.9 if pacing == "faster" else 1.12
        for seg in segments:
            low, high = _bounds(catalog, seg["shot_id"])
            want = max(0.5, float(seg["duration"]) * factor)
            want = min(want, max(0.5, high - float(seg["source_in"])))
            seg["duration"] = round(want, 3)
            seg["source_out"] = round(float(seg["source_in"]) + want, 3)
        changes.append(f"global pacing -> {pacing} (x{factor})")

    issues = data.get("issues") or data.get("actions") or data.get("segments") or []
    if isinstance(issues, dict):
        issues = [{"segment_id": k, **(v if isinstance(v, dict) else {"action": v})}
                  for k, v in issues.items()]
    for ref in issues:
        if not isinstance(ref, dict):
            ignored.append(f"malformed issue: {ref!r}")
            continue
        action = str(ref.get("action") or "").lower()
        if action not in VALID_ACTIONS:
            ignored.append(f"unsupported action: {action or '<empty>'}")
            continue
        idx = _find(segments, ref)
        if idx is None:
            ignored.append(f"segment not found: {ref.get('segment_id') or ref}")
            continue
        seg = segments[idx]
        reason = str(ref.get("reason") or ref.get("note") or "")
        if action == "remove":
            used.discard(seg["shot_id"])
            segments.pop(idx)
            changes.append(f"remove {seg['segment_id']} ({reason or 'no reason'})")
        elif action == "replace":
            replaced = _replace_segment(seg, brief, catalog, used, reason)
            if not replaced:
                ignored.append(f"no replacement candidate for {seg['segment_id']}")
                continue
            used.discard(seg["shot_id"])
            used.add(replaced["shot_id"])
            segments[idx] = replaced
            changes.append(f"replace {seg['segment_id']} -> {replaced['shot_id']} ({reason})")
        else:
            seconds = float(ref.get("seconds") or 0.5)
            signed = seconds if action == "extend" else -abs(seconds)
            low, high = _bounds(catalog, seg["shot_id"])
            want = float(seg["duration"]) + signed
            want = max(0.5, min(want, max(0.5, high - float(seg["source_in"]))))
            seg["duration"] = round(want, 3)
            seg["source_out"] = round(float(seg["source_in"]) + want, 3)
            changes.append(f"{action} {seg['segment_id']} by {signed:+.2f}s ({reason})")

    # ---- timeline rebuild --------------------------------------------------
    cursor = 0.0
    for seg in segments:
        seg["timeline_in"] = round(cursor, 3)
        seg["timeline_out"] = round(cursor + float(seg["duration"]), 3)
        cursor = round(cursor + float(seg["duration"]), 3)
    target = float(target_duration if target_duration is not None
                   else (brief.get("target_duration") or selection.get("total_duration") or 0))
    delta = round(target - cursor, 3)

    # ---- duration reconciliation ------------------------------------------
    if delta > 0:
        for seg in reversed(segments):
            if delta <= 0.01:
                break
            _, high = _bounds(catalog, seg["shot_id"])
            headroom = max(0.0, high - float(seg["source_out"]))
            add = min(delta, headroom)
            if add > 0.01:
                seg["duration"] = round(float(seg["duration"]) + add, 3)
                seg["source_out"] = round(float(seg["source_out"]) + add, 3)
                delta = round(delta - add, 3)
                changes.append(f"extend {seg['segment_id']} +{add:.2f}s to keep target duration")
    elif delta < -0.01:
        for seg in reversed(segments):
            if delta >= -0.01:
                break
            cut = min(float(seg["duration"]) - 0.5, -delta)
            if cut > 0.01:
                seg["duration"] = round(float(seg["duration"]) - cut, 3)
                seg["source_out"] = round(float(seg["source_out"]) - cut, 3)
                delta = round(delta + cut, 3)
                changes.append(f"trim {seg['segment_id']} -{cut:.2f}s to keep target duration")

    cursor = 0.0
    for i, seg in enumerate(segments):
        seg["timeline_in"] = round(cursor, 3)
        seg["timeline_out"] = round(cursor + float(seg["duration"]), 3)
        cursor = round(cursor + float(seg["duration"]), 3)
        seg["segment_id"] = f"SEG{i + 1:03d}"
        seg["transition"] = "fade_out" if i == len(segments) - 1 else "cut"

    revised = copy.deepcopy(selection)
    revised["segments"] = segments
    revised["total_duration"] = round(cursor, 3)
    revised["review"] = {
        "schema": "review-revision-v1",
        "applied": len(changes),
        "changes": changes,
        "ignored": ignored,
        "source_review": data,
    }
    revised["feasibility"] = {
        "ok": abs(cursor - target) <= 0.6 and bool(segments),
        "target_duration": target,
        "selected_duration": round(cursor, 3),
        "shortfall_sec": round(max(0.0, target - cursor), 2),
        "issues": [] if abs(cursor - target) <= 0.6 else [f"duration {cursor:.2f}s != {target:.2f}s"],
    }
    return revised
