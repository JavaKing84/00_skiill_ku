#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests: story-first director, explainable selection, EDL contract and editorial QC."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="ksk_video_director_"))
sys.path.insert(0, str(ROOT))

from ksk_platform.video.continuity import check_continuity  # noqa: E402
from ksk_platform.video.editorial_qc import score_editorial  # noqa: E402
from ksk_platform.video.selector import select_shots  # noqa: E402
from ksk_platform.video.story import TYPE_KEYWORDS, build_story_brief, validate_story_brief  # noqa: E402
from ksk_platform.video.storyboard import (build_edl, build_storyboard,  # noqa: E402
                                            validate_edl)


def shot(name: str, idx: int, tags: list[str], motion: str, light: str,
         dur: float = 5.0, quality: float = 0.7) -> dict:
    return {
        "shot_id": f"{name}:S{idx:02d}", "source": str(TMP / f"{name}.mp4"),
        "start": 0.0, "end": dur, "duration": dur,
        "shot_scale": "UNKNOWN", "scale_confidence": 0.0,
        "motion_score": {"fast": 0.2, "medium": 0.06, "slow": 0.02, "static": 0.002}[motion],
        "motion_label": motion, "brightness": {"bright": 0.7, "normal": 0.5,
                                               "low_key": 0.25, "dark": 0.12}[light],
        "lighting": light, "color_temperature": "neutral", "quality_score": quality,
        "face_area_ratio": None, "tags": tags, "unknowns": ["camera_motion"],
        "evidence": {"frames": []},
        "media": {"width": 640, "height": 360, "has_audio": True},
        "provided_metadata": {"license_status": "owned"},
    }


def catalog() -> list[dict]:
    return [
        shot("promo_hook_energy", 1, ["technology", "product", "fast", "hook"], "fast", "bright"),
        shot("promo_problem_dark", 1, ["problem", "pain", "slow", "technology"], "slow", "dark"),
        shot("promo_reveal_cyan", 1, ["product", "reveal", "technology"], "medium", "bright"),
        shot("promo_value_detail", 1, ["value", "detail", "product"], "slow", "normal"),
        shot("promo_scenario_city", 1, ["scenario", "city", "people"], "medium", "normal"),
        shot("promo_proof_data", 1, ["proof", "data", "trust"], "static", "normal"),
        shot("promo_brand_team", 1, ["brand", "team", "closing"], "slow", "normal"),
        shot("promo_value_speed", 1, ["value", "speed", "fast"], "fast", "bright"),
        shot("promo_cta_brand", 1, ["cta", "brand", "buy"], "static", "bright", dur=3),
    ]


def main() -> int:
    failures = []
    for name in ("promo_hook_energy", "promo_problem_dark", "promo_reveal_cyan",
                 "promo_value_detail", "promo_scenario_city", "promo_proof_data",
                 "promo_brand_team", "promo_value_speed", "promo_cta_brand"):
        (TMP / f"{name}.mp4").write_bytes(b"placeholder")
    cat = catalog()
    brief = build_story_brief("制作30秒竖屏科技产品宣传片，突出快和省", duration=30,
                              video_type="promo", aspect="9:16", material_catalog=cat)
    if not brief["validation"]["ok"]:
        failures.append(f"story brief invalid: {brief['validation']}")
    if len(brief["beats"]) != 7:
        failures.append(f"promo beat count {len(brief['beats'])}")

    sel = select_shots(cat, brief, "制作30秒竖屏科技产品宣传片，突出快和省")
    if not sel["feasibility"]["ok"]:
        failures.append(f"selection infeasible: {sel['feasibility']}")
    if len(sel["segments"]) < 7:
        failures.append(f"too few segments: {len(sel['segments'])}")
    beats = [s["beat_id"] for s in sel["segments"]]
    if set(beats) != {b["id"] for b in brief["beats"]}:
        failures.append(f"beats not fully covered: {beats}")
    for seg in sel["segments"]:
        if not seg["reasons"] or not str(seg["reasons"][0]).strip():
            failures.append(f"segment without reason: {seg['segment_id']}")
        if seg["score"] <= 0:
            failures.append(f"segment with zero score: {seg['segment_id']}")
    if abs(sel["total_duration"] - 30) > 0.6:
        failures.append(f"selection duration {sel['total_duration']}")

    # No duplicate source+range
    seen = []
    for seg in sel["segments"]:
        for prev in seen:
            if prev["source"] == seg["source"]:
                overlap = min(prev["source_out"], seg["source_out"]) - max(prev["source_in"], seg["source_in"])
                if overlap > 0.2:
                    failures.append(f"duplicate/overlap selection: {prev['segment_id']} {seg['segment_id']}")
        seen.append(seg)

    sb = build_storyboard(sel, brief)
    edl = build_edl(sel, sb, brief, width=540, height=960, fps=24)
    if not edl["validation"]["ok"]:
        failures.append(f"EDL invalid: {edl['validation']}")
    if len(edl["segments"]) != len(sel["segments"]):
        failures.append("storyboard/EDL segment count mismatch")
    for seg in edl["segments"]:
        for field in ("source_file", "source_in", "source_out", "timeline_in",
                      "timeline_out", "story_beat", "shot_role", "reason",
                      "transition", "audio_source", "subtitle", "score", "evidence"):
            if field not in seg:
                failures.append(f"EDL missing field {field}")
                break

    cont = check_continuity(edl["segments"], brief, cat)
    if cont["verdict"] == "FAIL":
        failures.append(f"continuity FAIL: {cont['checks']}")
    eq = score_editorial(edl, sb, sel, brief, cont,
                         technical_qc={"verdict": "PASS"}, materials=[
                             {"source": s["source"], "provided_metadata": {"license_status": "owned"}}
                             for s in cat])
    if eq["total_score"] < 80 or not eq["delivery_approved"]:
        failures.append(f"editorial QC too low: {eq['total_score']} {eq['verdict']} {eq['hard_gates']}")

    # insufficient material must fail honestly, not duplicate
    one = [cat[0]]
    brief2 = build_story_brief("30秒宣传片", duration=30, video_type="promo",
                               material_catalog=one)
    sel2 = select_shots(one, brief2, "30秒宣传片")
    if sel2["feasibility"]["ok"]:
        failures.append("insufficient material marked feasible")
    if len(sel2["segments"]) > 1:
        failures.append("insufficient material duplicated a shot")

    # all narrative structures allocate exact durations
    for vtype in TYPE_KEYWORDS:
        b = build_story_brief(f"{vtype} test", duration=24, video_type=vtype)
        v = validate_story_brief(b)
        if not v["ok"]:
            failures.append(f"{vtype} brief invalid: {v}")

    # ASR word cut must be an ERROR
    bad_segments = [dict(edl["segments"][0])]
    bad_segments[0]["source_out"] = 2.0
    asr = {"words": [{"source": bad_segments[0]["source_file"], "start": 1.0,
                      "end": 3.0, "word": "sentence"}]}
    cont2 = check_continuity(bad_segments, brief, cat, asr=asr)
    if not any(c["id"] == "speech_cut" and c["status"] == "ERROR" for c in cont2["checks"]):
        failures.append("ASR word cut not detected")

    # duplicate segments must be a hard ERROR
    dup = [dict(edl["segments"][0]), dict(edl["segments"][0])]
    dup[1]["segment_id"] = "DUP"
    cont3 = check_continuity(dup, brief, cat)
    if not any(c["id"] == "duplicates" and c["status"] == "ERROR" for c in cont3["checks"]):
        failures.append("duplicate segments not detected")

    # EDL without reason must fail validation
    bad_edl = {"target_duration": 3, "segments": [dict(edl["segments"][0])]}
    bad_edl["segments"][0]["reason"] = ""
    if validate_edl(bad_edl)["ok"]:
        failures.append("EDL without reason passed validation")

    if failures:
        print("FAIL", failures)
        return 2
    print(f"PASS test_ksk_video_director: {len(sel['segments'])} segments, "
          f"editorial {eq['total_score']}/100, EDL/continuity/ASR/duplicate gates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
