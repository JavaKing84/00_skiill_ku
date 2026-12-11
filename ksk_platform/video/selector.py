"""Explainable shot selection and beat matching.

This module is the antidote to "pretty clips randomly concatenated": every
selected segment must serve a story beat, and carries a score breakdown plus a
human-readable reason.  Selection never invents visual semantics; it scores
measured facts and user-provided tags, and records UNKNOWN when evidence is
missing.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

STOPWORDS = {
    "帮我", "请", "制作", "剪辑", "视频", "素材", "一个", "一段", "生成", "做成", "成片",
    "秒", "竖屏", "横屏", "宣传片", "要求", "需要", "使用", "我的", "适合", "找到",
    "make", "video", "clip", "please", "with", "using", "the", "and", "for",
}

BILINGUAL = {
    "科技": ["technology", "tech"], "技术": ["technology", "tech"],
    "产品": ["product"], "宣传": ["promo", "promotion", "commercial"],
    "广告": ["ad", "advertisement", "commercial"], "品牌": ["brand"],
    "快": ["fast", "speed", "energy"], "省": ["value", "save", "efficient"],
    "人物": ["person", "portrait", "people"], "访谈": ["interview"],
    "采访": ["interview"], "讲解": ["explain", "interview"],
    "城市": ["city", "urban"], "问题": ["problem"], "痛点": ["pain", "problem"],
    "冲突": ["conflict", "tension"], "行动": ["action", "work"],
    "转折": ["turn", "change"], "结果": ["result"], "收束": ["resolution", "ending"],
    "高潮": ["climax", "peak"], "证据": ["evidence", "proof"], "数据": ["data", "chart"],
    "背景": ["background", "context"], "故事": ["story"], "情绪": ["emotion"],
    "暗": ["dark", "low_key"], "亮": ["bright"], "慢": ["slow"], "静": ["static"],
    "特写": ["closeup", "close"], "细节": ["detail"], "场景": ["scenario", "scene"],
    "使用": ["use", "usage"], "人": ["people", "person"], "早": ["morning"],
    "夜": ["night"], "风暴": ["storm"], "跑": ["run", "chase"],
    "重建": ["rebuild"], "希望": ["hope"], "平静": ["calm"], "温暖": ["warm"],
    "冷": ["cool"], "产品亮相": ["reveal"], "价值": ["value"], "可信": ["trust"],
    "行动号召": ["cta", "call"], "证明": ["proof", "evidence"], "科技产品": ["technology", "product"],
}


def expand_terms(items: list[str]) -> list[str]:
    out = []
    for item in items:
        if item not in out:
            out.append(item)
        for zh, ens in BILINGUAL.items():
            if zh in item or item in zh:
                for en in ens:
                    if en not in out:
                        out.append(en)
    return out


EMOTION_PROFILE = {
    "surprise": {"motion": {"fast", "medium"}, "brightness": (0.45, 0.85)},
    "tension": {"motion": {"medium", "fast"}, "brightness": (0.10, 0.50)},
    "relief": {"motion": {"slow", "medium", "static"}, "brightness": (0.40, 0.85)},
    "confidence": {"motion": {"slow", "medium", "static"}, "brightness": (0.40, 0.85)},
    "aspiration": {"motion": {"medium", "slow"}, "brightness": (0.50, 0.95)},
    "trust": {"motion": {"static", "slow"}, "brightness": (0.35, 0.80)},
    "resolve": {"motion": {"static", "slow"}, "brightness": (0.40, 0.85)},
    "curiosity": {"motion": {"medium", "slow"}, "brightness": (0.25, 0.75)},
    "calm": {"motion": {"static", "slow"}, "brightness": (0.30, 0.75)},
    "clarity": {"motion": {"slow", "static"}, "brightness": (0.50, 0.90)},
    "interest": {"motion": {"medium", "slow"}, "brightness": (0.35, 0.80)},
    "determination": {"motion": {"medium", "fast"}, "brightness": (0.35, 0.80)},
    "anticipation": {"motion": {"medium", "fast"}, "brightness": (0.30, 0.75)},
    "catharsis": {"motion": {"fast"}, "brightness": (0.55, 0.95)},
    "reflection": {"motion": {"static", "slow"}, "brightness": (0.20, 0.65)},
    "mystery": {"motion": {"slow", "static"}, "brightness": (0.10, 0.45)},
}


def terms(text: str) -> list[str]:
    text = (text or "").lower()
    ascii_terms = re.findall(r"[a-z0-9_\-]{2,}", text)
    cjk_chunks = re.findall(r"[\u4e00-\u9fff]{2,}", text)
    cjk_terms = []
    for chunk in cjk_chunks:
        for i in range(len(chunk) - 1):
            term = chunk[i:i + 2]
            if term not in STOPWORDS:
                cjk_terms.append(term)
    words = [w for w in ascii_terms + cjk_chunks if w not in STOPWORDS]
    out = []
    for t in words + cjk_terms:
        if t not in STOPWORDS and t not in out:
            out.append(t)
    return out[:60]


def _shot_text(shot: dict) -> str:
    parts = [shot.get("shot_id", ""), Path(shot.get("source", "")).stem,
             shot.get("shot_scale", ""), shot.get("motion_label", ""),
             shot.get("lighting", ""), shot.get("color_temperature", "")]
    parts += [str(x) for x in shot.get("tags", [])]
    supplied = shot.get("provided_metadata") or {}
    for key in ("description", "scene", "subject", "keywords", "title"):
        if supplied.get(key):
            val = supplied[key]
            parts.append(" ".join(val) if isinstance(val, list) else str(val))
    return " ".join(parts).lower()


def _keyword_relevance(shot: dict, beat: dict, goal_terms: list[str]) -> tuple[float, list[str], list[str]]:
    hay = _shot_text(shot)
    beat_terms = expand_terms(terms(" ".join(str(beat.get(k, "")) for k in
                                             ("stage", "purpose", "information", "audience_question"))))
    goal_set = expand_terms(list(dict.fromkeys(goal_terms)))
    beat_only = [t for t in beat_terms if t not in goal_set]
    goal_hits = [t for t in goal_set if t in hay]
    beat_hits = [t for t in beat_only if t in hay]
    hits = goal_hits + beat_hits
    misses = [t for t in beat_only + goal_set if t not in hay][:12]
    if not goal_set and not beat_only:
        return 8.0, ["no semantic query terms; neutral relevance score"], []
    score = min(30.0, 8.0 + 4.0 * len(goal_hits) + 8.0 * len(beat_hits))
    if not hits:
        reasons = ["no keyword evidence in filename/tags; neutral 8 points (not fabricated)"]
    else:
        reasons = [f"beat keywords: {', '.join(beat_hits[:6]) or '-'}; "
                   f"goal keywords: {', '.join(goal_hits[:6]) or '-'} "
                   f"(+{min(22.0, 4.0 * len(goal_hits) + 8.0 * len(beat_hits)):.0f})"]
    return score, reasons, misses


def _visual_fit(shot: dict, beat: dict) -> tuple[float, list[str]]:
    req = beat.get("required_visual") or {}
    score = 6.0
    reasons = []
    motion_req = [str(x) for x in (req.get("motion") or [])]
    if motion_req:
        if shot.get("motion_label") in motion_req:
            score += 8
            reasons.append(f"motion {shot.get('motion_label')} matches {motion_req}")
        else:
            reasons.append(f"motion {shot.get('motion_label')} not in {motion_req}")
    light_req = [str(x) for x in (req.get("lighting") or [])]
    if light_req:
        if shot.get("lighting") in light_req:
            score += 6
            reasons.append(f"lighting {shot.get('lighting')} matches {light_req}")
        else:
            reasons.append(f"lighting {shot.get('lighting')} not in {light_req}")
    scale_req = [str(x) for x in (req.get("shot_scale") or [])]
    if scale_req:
        if shot.get("shot_scale") in scale_req:
            score += 6
            reasons.append(f"shot scale {shot.get('shot_scale')} matches")
        elif shot.get("shot_scale") == "UNKNOWN":
            score += 2
            reasons.append("shot scale UNKNOWN; neutral credit, no guess")
        else:
            reasons.append(f"shot scale {shot.get('shot_scale')} not in {scale_req}")
    return min(25.0, score), reasons


def _emotion_fit(shot: dict, beat: dict) -> tuple[float, list[str]]:
    emo = str(beat.get("desired_emotion") or "")
    prof = EMOTION_PROFILE.get(emo)
    if not prof:
        return 7.0, [f"emotion {emo or 'UNKNOWN'} has no profile; neutral"]
    score = 5.0
    reasons = []
    if shot.get("motion_label") in prof["motion"]:
        score += 5
        reasons.append(f"motion supports {emo}")
    lo, hi = prof["brightness"]
    b = float(shot.get("brightness") or 0.5)
    closeness = max(0.0, 1.0 - abs(b - (lo + hi) / 2) / max(0.01, (hi - lo) / 2))
    score += 5 * closeness
    reasons.append(f"brightness {b:.2f} vs {emo} range {lo:.2f}-{hi:.2f}")
    return min(15.0, score), reasons


def _quality(shot: dict) -> tuple[float, list[str]]:
    q = float(shot.get("quality_score") or 0.0)
    dur = float(shot.get("duration") or 0.0)
    dur_score = 1.0 if 1.2 <= dur <= 8 else (0.6 if 0.8 <= dur <= 12 else 0.2)
    return min(15.0, 10 * q + 5 * dur_score), [f"quality {q:.2f}; duration {dur:.2f}s"]


def _continuity(shot: dict, prev: dict | None) -> tuple[float, list[str]]:
    if not prev:
        return 10.0, ["first shot; no continuity constraint"]
    score = 6.0
    reasons = []
    if shot.get("shot_scale") == prev.get("shot_scale") and shot.get("shot_scale") != "UNKNOWN":
        reasons.append("same shot scale as previous (monotony risk)")
    else:
        score += 4
        reasons.append("shot scale changes from previous (visual rhythm)")
    if shot.get("source") != prev.get("source"):
        score += 3
        reasons.append("new source file")
    else:
        reasons.append("same source file")
    if shot.get("color_temperature") != prev.get("color_temperature"):
        score += 2
        reasons.append("color temperature changes")
    return min(15.0, score), reasons


def score_shot(shot: dict, beat: dict, prev: dict | None, usage: dict[str, int],
               goal_terms: list[str], remaining: float | None = None,
               source_usage: dict[str, int] | None = None) -> dict:
    rel, rel_r, misses = _keyword_relevance(shot, beat, goal_terms)
    vis, vis_r = _visual_fit(shot, beat)
    emo, emo_r = _emotion_fit(shot, beat)
    qua, qua_r = _quality(shot)
    con, con_r = _continuity(shot, prev)
    duration_fit = 0.0
    fit_reasons = []
    if remaining is not None and remaining > 0:
        sdur = float(shot.get("duration") or 0)
        if sdur >= remaining - 0.05:
            duration_fit = 6.0
            fit_reasons.append("single shot can cover the beat target")
        elif remaining - sdur < 1.0:
            duration_fit = -8.0
            fit_reasons.append("would leave a tiny tail (<1s); penalized")
    base = rel + vis + emo + qua + con + duration_fit
    sem_score = 0.0
    sem_reasons: list[str] = []
    semantic = shot.get("semantic") or {}
    if semantic.get("status") == "OBSERVED":
        haystack = " ".join(str(x) for x in [
            semantic.get("description"), semantic.get("setting"), semantic.get("emotion"),
            *(semantic.get("subjects") or []), *(semantic.get("actions") or []),
        ]).lower()
        beat_text = " ".join(str(beat.get(k) or "") for k in
                             ("purpose", "emotion", "stage", "shot_role")).lower()
        hits = {t for t in (list(goal_terms or []) + terms(beat_text)) if t and t in haystack}
        if hits:
            sem_score = min(8.0, 2.0 * len(hits))
            sem_reasons.append("语义命中: " + ", ".join(sorted(hits)[:4]))
            base += sem_score
    penalty = 0.0
    reasons = []
    used = usage.get(shot["shot_id"], 0)
    if used:
        penalty += 15 * used
        reasons.append(f"reuse penalty -{15 * used} (used {used}x)")
    src_used = (source_usage or {}).get(shot.get("source", ""), 0)
    if src_used:
        penalty += 5 * src_used
        reasons.append(f"same source already used {src_used}x (-{5 * src_used})")
    if float(shot.get("duration") or 0) < 0.8:
        penalty += 12
        reasons.append("shot shorter than 0.8s -12")
    total = max(0.0, min(100.0, base - penalty))
    return {
        "shot_id": shot["shot_id"],
        "total": round(total, 2),
        "breakdown": {
            "relevance": round(rel, 2), "visual_fit": round(vis, 2),
            "emotion_fit": round(emo, 2), "quality": round(qua, 2),
            "continuity": round(con, 2), "duration_fit": round(duration_fit, 2),
            "semantic": round(sem_score, 2),
            "penalty": round(penalty, 2),
        },
        "reasons": reasons + fit_reasons + rel_r + vis_r + emo_r + qua_r + con_r + sem_reasons,
        "keyword_misses": misses,
    }


def _segment_key(source: str, start: float, dur: float) -> str:
    return f"{Path(source).stem}:{start:.2f}+{dur:.2f}"


def select_shots(catalog: list[dict], brief: dict, goal: str,
                 exclusions: list[str] | None = None,
                 max_reuse: int = 1, max_segments_per_beat: int = 4) -> dict:
    beats = brief.get("beats") or []
    excluded = set(exclusions or [])
    usage: dict[str, int] = {}
    source_usage: dict[str, int] = {}
    segments: list[dict] = []
    beat_reports = []
    issues: list[str] = []
    shortfall = 0.0
    prev = None
    goal_terms = terms(goal + " " + (brief.get("core_message") or ""))

    for beat in beats:
        target = float(beat.get("target_duration", 0))
        remaining = target
        chosen = []
        rejected = []
        attempts = 0
        while (remaining > 0.45 and attempts < max_segments_per_beat * 4
               and len(chosen) < max_segments_per_beat):
            attempts += 1
            candidates = []
            for shot in catalog:
                if shot["shot_id"] in excluded:
                    continue
                if usage.get(shot["shot_id"], 0) >= max_reuse:
                    continue
                sc = score_shot(shot, beat, prev or (chosen[-1] if chosen else None),
                                usage, goal_terms, remaining=remaining,
                                source_usage=source_usage)
                candidates.append((sc["total"], shot, sc))
            if not candidates:
                # Do not silently reuse an already used shot.  Insufficient
                # unique material is a real production constraint; report it
                # and let the caller add material or shorten the target.
                issues.append(f"beat {beat.get('id')}: no unused shot available")
                break
            candidates.sort(key=lambda x: x[0], reverse=True)
            total, shot, sc = candidates[0]
            if total <= 0:
                break
            take = min(remaining, float(shot["duration"]))
            # avoid tiny tail segments
            if remaining - take < 0.6 and remaining > 1.2:
                take = min(float(shot["duration"]), remaining)
            if take < 0.45:
                rejected.append({"shot_id": shot["shot_id"], "reason": "too short for remaining beat time"})
                break
            key = _segment_key(shot["source"], shot["start"], take)
            if key in excluded:
                excluded.add(shot["shot_id"])
                continue
            role = f"{beat.get('stage')} / {beat.get('purpose', 'story beat')}"
            reasons = [
                f"承担「{beat.get('stage')}」节点：{beat.get('purpose', '')}",
                f"评分 {sc['total']:.1f}/100（相关 {sc['breakdown']['relevance']:.0f}，"
                f"视觉匹配 {sc['breakdown']['visual_fit']:.0f}，情绪 {sc['breakdown']['emotion_fit']:.0f}，"
                f"质量 {sc['breakdown']['quality']:.0f}，连续性 {sc['breakdown']['continuity']:.0f}）",
                f"时长 {take:.2f}s，占本节点目标 {target:.2f}s 的 {take / max(0.01, target):.0%}",
            ] + sc["reasons"][:5]
            chosen.append({
                "segment_id": f"SEG{len(segments) + 1:03d}",
                "shot_id": shot["shot_id"],
                "source": shot["source"],
                "source_in": round(float(shot["start"]), 3),
                "source_out": round(float(shot["start"]) + take, 3),
                "duration": round(take, 3),
                "beat_id": beat.get("id"),
                "beat_stage": beat.get("stage"),
                "beat_purpose": beat.get("purpose"),
                "shot_role": role,
                "score": sc["total"],
                "score_breakdown": sc["breakdown"],
                "reasons": reasons,
                "evidence": {
                    "source_shot": shot["shot_id"],
                    "shot_scale": shot.get("shot_scale"),
                    "motion": shot.get("motion_label"),
                    "brightness": shot.get("brightness"),
                    "quality": shot.get("quality_score"),
                    "frames": (shot.get("evidence") or {}).get("frames", []),
                    "unknowns": shot.get("unknowns", []),
                },
                "transition": "cut",
                "audio_source": "source" if (shot.get("media") or {}).get("has_audio") else "silence",
                "subtitle": beat.get("voiceover") or "",
                "reuse": usage.get(shot["shot_id"], 0) + 1,
            })
            usage[shot["shot_id"]] = usage.get(shot["shot_id"], 0) + 1
            source_usage[shot["source"]] = source_usage.get(shot["source"], 0) + 1
            remaining = round(remaining - take, 3)
            prev = shot
            if remaining <= 0.45:
                break
        # Absorb a small tail by extending the last chosen segment when the
        # source shot has unused frames.  This avoids 0.3s orphan cuts.
        if 0.45 < remaining < 1.0 and chosen and prev:
            avail = float(prev["end"]) - float(chosen[-1]["source_out"])
            add = min(remaining, max(0.0, avail))
            if add > 0.05:
                chosen[-1]["source_out"] = round(chosen[-1]["source_out"] + add, 3)
                chosen[-1]["duration"] = round(chosen[-1]["duration"] + add, 3)
                remaining = round(remaining - add, 3)
        if remaining > 0.45:
            shortfall += remaining
            issues.append(f"beat {beat.get('id')} short by {remaining:.2f}s")
        if chosen:
            chosen[-1]["transition"] = "fade_out" if beat is beats[-1] else "cut"
        segments.extend(chosen)
        audit = []
        for sh in catalog:
            sc = score_shot(sh, beat, None, usage, goal_terms)
            audit.append((sc["total"], sh, sc))
        audit.sort(key=lambda x: x[0], reverse=True)
        beat_reports.append({
            "beat_id": beat.get("id"), "stage": beat.get("stage"),
            "target_duration": target,
            "selected_duration": round(sum(s["duration"] for s in chosen), 2),
            "segments": [s["segment_id"] for s in chosen],
            "top_candidates": [
                {"shot_id": s["shot_id"], "score": sc["total"],
                 "breakdown": sc["breakdown"]}
                for _, s, sc in audit[:3]
            ],
            "rejected": rejected[:3],
        })

    # Timeline placement
    cursor = 0.0
    for i, seg in enumerate(segments):
        seg["timeline_in"] = round(cursor, 3)
        seg["timeline_out"] = round(cursor + seg["duration"], 3)
        cursor = seg["timeline_out"]
        seg["segment_id"] = f"SEG{i + 1:03d}"
    total = round(cursor, 3)
    target = float(brief.get("target_duration", 0))
    if abs(total - target) > 0.5 and segments:
        # extend the last segment with available source tail before trimming
        delta = round(target - total, 3)
        if delta > 0:
            last = segments[-1]
            shot = next((s for s in catalog if s["shot_id"] == last["shot_id"]), None)
            if shot:
                avail = float(shot["end"]) - last["source_out"]
                add = min(delta, max(0.0, avail))
                last["source_out"] = round(last["source_out"] + add, 3)
                last["duration"] = round(last["duration"] + add, 3)
                last["timeline_out"] = round(last["timeline_out"] + add, 3)
                total = round(total + add, 3)
        elif delta < 0:
            last = segments[-1]
            cut = min(last["duration"] - 0.5, -delta)
            if cut > 0:
                last["source_out"] = round(last["source_out"] - cut, 3)
                last["duration"] = round(last["duration"] - cut, 3)
                last["timeline_out"] = round(last["timeline_out"] - cut, 3)
                total = round(total - cut, 3)
    feasibility = {
        "ok": abs(total - target) <= 0.6 and not issues,
        "target_duration": target,
        "selected_duration": total,
        "shortfall_sec": round(max(0.0, target - total), 2),
        "issues": issues,
    }
    return {
        "schema": "shot-selection-v2",
        "goal": goal,
        "video_type": brief.get("video_type"),
        "feasibility": feasibility,
        "segments": segments,
        "beat_reports": beat_reports,
        "total_duration": total,
        "usage": usage,
        "unknowns": [
            "180-degree axis / eyeline: requires camera or tracking evidence; not fabricated",
            "camera movement type: not inferred from still frames",
        ],
    }
