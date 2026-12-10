"""Professional continuity checks, with honest UNKNOWNs.

Hard checks: timeline gaps/overlaps, source range overrun, duplicate content,
cuts inside ASR words (when word timestamps exist), missing story beats.
Heuristic warnings: action cut during high motion, audio jumps, scale monotony,
mechanical rhythm.  Axis/eyeline are UNKNOWN unless real tracking evidence
exists; this module does not invent it.
"""
from __future__ import annotations

from pathlib import Path
from statistics import mean, pstdev
from typing import Any


def _check(cid: str, name: str, status: str, message: str,
           evidence: Any = None, confidence: float = 1.0) -> dict:
    return {"id": cid, "name": name, "status": status, "message": message,
            "evidence": evidence, "confidence": confidence}


def check_continuity(segments: list[dict], brief: dict, catalog: list[dict],
                     asr: dict | None = None) -> dict:
    checks: list[dict] = []
    by_shot = {s["shot_id"]: s for s in catalog}

    # 1. timeline continuity
    gaps = []
    cursor = 0.0
    for i, seg in enumerate(segments):
        if abs(float(seg.get("timeline_in", 0)) - cursor) > 0.05:
            gaps.append({"segment": seg.get("segment_id"), "expected_in": round(cursor, 3),
                         "actual_in": seg.get("timeline_in")})
        if float(seg.get("duration", 0)) <= 0:
            gaps.append({"segment": seg.get("segment_id"), "error": "non-positive duration"})
        cursor = float(seg.get("timeline_out", cursor))
    checks.append(_check("timeline", "时间轴连续", "PASS" if not gaps else "ERROR",
                         "时间轴无空隙/重叠" if not gaps else f"发现 {len(gaps)} 处时间轴异常",
                         gaps))

    # 2. source range
    overruns = []
    for seg in segments:
        shot = by_shot.get(seg.get("shot_id"))
        if not shot:
            overruns.append({"segment": seg.get("segment_id"), "error": "unknown shot"})
            continue
        if seg["source_in"] < float(shot["start"]) - 0.01 or \
                seg["source_out"] > float(shot["end"]) + 0.05:
            overruns.append({
                "segment": seg.get("segment_id"),
                "range": [seg["source_in"], seg["source_out"]],
                "shot_range": [shot["start"], shot["end"]],
            })
    checks.append(_check("source_range", "素材区间合法", "PASS" if not overruns else "ERROR",
                         "所有段均落在源镜头范围内" if not overruns else f"{len(overruns)} 段越界",
                         overruns))

    # 3. duplicate / overlapping content
    duplicates = []
    seen: list[dict] = []
    for seg in segments:
        seg_src = seg.get("source") or seg.get("source_file") or ""
        for prev in seen:
            prev_src = prev.get("source") or prev.get("source_file") or ""
            if Path(prev_src).name == Path(seg_src).name:
                overlap = min(prev["source_out"], seg["source_out"]) - max(prev["source_in"], seg["source_in"])
                if overlap > 0.2:
                    duplicates.append({"a": prev["segment_id"], "b": seg["segment_id"],
                                       "overlap_sec": round(overlap, 2)})
        seen.append(seg)
    checks.append(_check("duplicates", "重复镜头", "PASS" if not duplicates else "ERROR",
                         "无重复/重叠取材" if not duplicates else f"发现 {len(duplicates)} 处重复内容",
                         duplicates))

    # 4. cuts inside words (needs ASR word timestamps)
    if asr and asr.get("words"):
        bad_cuts = []
        for seg in segments:
            cut = seg["source_out"]
            seg_src = seg.get("source") or seg.get("source_file") or ""
            for w in asr["words"]:
                if Path(w.get("source", "")).name == Path(seg_src).name \
                        and float(w.get("start", 0)) + 0.05 < cut < float(w.get("end", 0)) - 0.05:
                    bad_cuts.append({"segment": seg["segment_id"], "cut": cut,
                                     "word": w.get("word") or w.get("text")})
                    break
        checks.append(_check("speech_cut", "对白完整", "PASS" if not bad_cuts else "ERROR",
                             "未在词中间下刀" if not bad_cuts else f"{len(bad_cuts)} 处切在词中",
                             bad_cuts))
    else:
        checks.append(_check("speech_cut", "对白完整", "UNKNOWN",
                             "无词级 ASR 数据；无法证明切点不落在词中，未伪造 PASS",
                             None, 0.0))

    # 5. action cut heuristic
    action_risks = []
    for seg in segments[:-1]:
        shot = by_shot.get(seg.get("shot_id"))
        if shot and shot.get("motion_label") == "fast":
            action_risks.append({"segment": seg.get("segment_id"),
                                 "motion": shot.get("motion_label"),
                                 "note": "cut while source shot has fast motion; verify action completion"})
    checks.append(_check("action_cut", "动作衔接", "WARN" if action_risks else "PASS",
                         f"{len(action_risks)} 处快速运动镜头在切点前结束，需人工确认动作是否完成"
                         if action_risks else "无快速运动镜头切点风险",
                         action_risks, 0.5 if action_risks else 0.7))

    # 6. audio continuity
    audio_jumps = []
    for a, b in zip(segments, segments[1:]):
        if a.get("audio_source") != b.get("audio_source"):
            audio_jumps.append({"a": a.get("segment_id"), "b": b.get("segment_id"),
                                "from": a.get("audio_source"), "to": b.get("audio_source")})
    checks.append(_check("audio_continuity", "声音连续", "WARN" if audio_jumps else "PASS",
                         f"{len(audio_jumps)} 处音源类型跳变" if audio_jumps else "音源类型一致",
                         audio_jumps, 0.6))

    # 7. shot scale monotony
    scales = [s.get("evidence", {}).get("shot_scale") for s in segments]
    monotony = []
    run = 1
    for i in range(1, len(scales)):
        if scales[i] == scales[i - 1] and scales[i] not in (None, "UNKNOWN"):
            run += 1
            if run >= 3:
                monotony.append({"start_index": i - run + 1, "scale": scales[i], "count": run})
        else:
            run = 1
    checks.append(_check("scale_rhythm", "景别变化", "WARN" if monotony else "PASS",
                         "景别有变化" if not monotony else "连续 3 个以上同景别，节奏可能单调",
                         monotony, 0.5))

    # 8. rhythm: no uniform durations, no excessive fragmentation
    durs = [float(s.get("duration", 0)) for s in segments]
    rhythm_issues = []
    if len(durs) >= 4:
        cv = pstdev(durs) / mean(durs) if mean(durs) else 0
        if cv < 0.12:
            rhythm_issues.append({"type": "uniform", "cv": round(cv, 3),
                                  "message": "镜头时长方差过低，像机械卡点"})
    short_ratio = sum(1 for d in durs if d < 0.8) / len(durs) if durs else 0
    if short_ratio > 0.35:
        rhythm_issues.append({"type": "fragmented", "short_ratio": round(short_ratio, 3)})
    checks.append(_check("rhythm", "剪辑节奏", "WARN" if rhythm_issues else "PASS",
                         "节奏有时长变化且无过度碎片化" if not rhythm_issues else "节奏存在机械/碎片化风险",
                         rhythm_issues, 0.6))

    # 9. story beat order and coverage
    order = [s.get("story_beat") or s.get("beat_id") for s in segments]
    brief_order = [b.get("id") for b in (brief.get("beats") or [])]
    positions = {b: i for i, b in enumerate(brief_order)}
    seq = [positions.get(b, -1) for b in order if b in positions]
    order_ok = all(seq[i] <= seq[i + 1] for i in range(len(seq) - 1)) if seq else False
    covered = sorted(set(order), key=lambda x: positions.get(x, 999))
    missing = [b for b in brief_order if b not in covered]
    checks.append(_check("story_order", "叙事顺序", "PASS" if order_ok and not missing else "ERROR",
                         "故事节点顺序正确且全部覆盖" if order_ok and not missing
                         else f"顺序错误或缺失节点：missing={missing}",
                         {"order": order, "missing": missing}))

    # 10. honest unknowns
    for cid, name, reason in (
        ("axis_180", "180 度轴线", "缺少机位/人物朝向追踪数据，无法可靠判定越轴"),
        ("eyeline", "视线匹配", "缺少人物视线方向检测，无法可靠判定"),
        ("spatial", "空间连续性", "缺少场景图/机位关系，无法可靠判定"),
        ("action_detail", "动作细节连续性", "无逐帧动作完成度模型，仅能用运动量做风险提示"),
    ):
        checks.append(_check(cid, name, "UNKNOWN", reason, None, 0.0))

    counts = {"pass": sum(c["status"] == "PASS" for c in checks),
              "warn": sum(c["status"] == "WARN" for c in checks),
              "error": sum(c["status"] == "ERROR" for c in checks),
              "unknown": sum(c["status"] == "UNKNOWN" for c in checks)}
    return {
        "schema": "continuity-report-v2",
        "verdict": "FAIL" if counts["error"] else ("WARN" if counts["warn"] else "PASS"),
        "counts": counts,
        "checks": checks,
    }
