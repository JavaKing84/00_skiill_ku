#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a real before/after comparison for the promo case.

"Before" is a naive filename-order, equal-duration concatenation — the behavior
the old pipeline allowed once an EDL existed.  "After" is the latest successful
director workflow in the runtime DB.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.orchestrator import Orchestrator  # noqa: E402
from ksk_platform.video.continuity import check_continuity  # noqa: E402
from ksk_platform.video.editorial_qc import editorial_markdown, score_editorial  # noqa: E402
from ksk_platform.video.render import (run_montage, technical_qc)  # noqa: E402
from ksk_platform.video.storyboard import validate_edl  # noqa: E402

OUT = ROOT / "_reports" / "video_comparison"


def montage_json(segments: list[dict], width: int, height: int, fps: int) -> dict:
    return {
        "width": width, "height": height, "fps": fps, "grade": "none",
        "fit": "blur_pad", "fade_out": 1.0, "bgm": {},
        "segments": [{"src": s.get("source_file") or s["source"], "start": s["source_in"],
                      "dur": s.get("dur") or s["duration"], "label": s.get("label", s["segment_id"])}
                     for s in segments],
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    orch = Orchestrator()
    candidates = [w for w in orch.list_workflows(100)
                  if w["status"] == "SUCCEEDED" and "科技产品" in w["goal"]
                  and "30秒" in w["goal"]]
    if not candidates:
        print("FAIL no successful 30s promo workflow found")
        return 2
    wid = candidates[0]["workflow_id"]
    get = lambda tid: orch.store.get_task(f"{wid}__{tid}")["output"]  # noqa: E731
    profiles = get("video_ingest")["profiles"]
    catalog = get("video_ingest")["catalog"]
    brief = get("video_story")["brief"]
    after_sel = get("video_select")["selection"]
    after_edl = get("video_final")["edl"]
    after_tech = get("video_technical_qc")["technical_qc"]
    after_ed = get("video_editorial_qc")["editorial_qc"]

    # ---------------- baseline: filename order, equal durations, no story --------
    target = 30.0
    shots = sorted(catalog, key=lambda s: (s["source"], s["start"]))
    n = 8
    base_segments = []
    cursor = 0.0
    per = round(target / n, 3)
    for i in range(n):
        shot = shots[i % len(shots)]
        take = min(per, float(shot["duration"]))
        base_segments.append({
            "segment_id": f"B{i + 1:03d}", "label": f"B{i + 1:03d}",
            "shot_id": shot["shot_id"], "source": shot["source"], "source_in": 0.0,
            "source_out": round(take, 3), "duration": round(take, 3), "dur": round(take, 3),
            "beat_id": "baseline", "beat_stage": "baseline",
            "beat_purpose": "concatenate clips in filename order",
            "shot_role": "naive concatenation", "score": 50.0,
            "score_breakdown": {}, "reasons": ["pre-upgrade baseline: no story, no selection rationale"],
            "evidence": {"source_shot": shot["shot_id"]}, "transition": "cut",
            "audio_source": "source", "subtitle": "",
            "timeline_in": round(cursor, 3),
            "timeline_out": round(cursor + take, 3),
        })
        cursor += take
    # adjust last to exactly 30s if source allows
    if base_segments:
        delta = round(target - cursor, 3)
        if delta:
            last = base_segments[-1]
            shot = next(s for s in shots if s["shot_id"] == last["shot_id"])
            avail = float(shot["end"]) - last["source_out"]
            add = min(delta, max(0.0, avail))
            last["duration"] = round(last["duration"] + add, 3)
            last["source_out"] = round(last["source_out"] + add, 3)
            last["timeline_out"] = round(last["timeline_out"] + add, 3)
            cursor = round(cursor + add, 3)
    baseline_edl = {
        "schema": "baseline-edl", "target_duration": target,
        "width": 540, "height": 960, "fps": 24,
        "segments": base_segments,
    }
    baseline_storyboard = {
        "schema": "baseline-storyboard", "target_duration": target,
        "rows": [{"segment_id": s["segment_id"], "timeline_in": s["timeline_in"],
                  "timeline_out": s["timeline_out"], "duration": s["duration"],
                  "story_beat": "baseline", "stage": "baseline",
                  "shot_content": Path(s["source"]).name,
                  "function": "naive concatenation", "audio": s["audio_source"],
                  "subtitle": "", "transition": "cut", "reason": s["reasons"][0],
                  "score": 50.0, "evidence": s["evidence"],
                  "source": s["source"], "source_in": s["source_in"],
                  "source_out": s["source_out"]} for s in base_segments],
    }
    baseline_sel = {"segments": base_segments}
    base_mp4 = OUT / "baseline.mp4"
    mj = OUT / "baseline_montage.json"
    mj.write_text(json.dumps(montage_json(base_segments, 540, 960, 24), ensure_ascii=False,
                             indent=2), encoding="utf-8")
    render_report = run_montage(mj, base_mp4, OUT / "baseline_parts")
    base_tech = technical_qc(base_mp4, OUT / "baseline_qc",
                             plan_json=str(base_mp4.with_suffix(".json")))
    base_cont = check_continuity(base_segments, brief, catalog)
    base_ed = score_editorial(baseline_edl, baseline_storyboard, baseline_sel, brief,
                              base_cont, technical_qc=base_tech, materials=profiles,
                              render_report=render_report)

    comparison = {
        "schema": "video-before-after-v2",
        "workflow_id": wid,
        "case": "30s vertical tech promo",
        "before": {
            "description": "filename-order equal-duration concatenation (pre-upgrade behavior)",
            "video": str(base_mp4), "segments": len(base_segments),
            "beats_covered": 0, "technical_qc": base_tech.get("verdict"),
            "editorial_score": base_ed["total_score"], "editorial_verdict": base_ed["verdict"],
            "delivery_approved": base_ed["delivery_approved"],
            "dimensions": {d["name"]: d["score"] for d in base_ed["dimensions"]},
        },
        "after": {
            "description": "Story Brief -> explainable selection -> Storyboard/EDL -> rough gate -> final",
            "video": get("video_final")["video"], "segments": len(after_edl["segments"]),
            "beats_covered": len({s["story_beat"] for s in after_edl["segments"]}),
            "technical_qc": after_tech.get("verdict"),
            "editorial_score": after_ed["total_score"], "editorial_verdict": after_ed["verdict"],
            "delivery_approved": after_ed["delivery_approved"],
            "dimensions": {d["name"]: d["score"] for d in after_ed["dimensions"]},
        },
        "improvement": {
            "editorial_points": round(after_ed["total_score"] - base_ed["total_score"], 1),
            "beats_covered_delta": len({s["story_beat"] for s in after_edl["segments"]}) - 0,
            "before_has_reasons": False,
            "after_has_reasons": all(s.get("reason") for s in after_edl["segments"]),
        },
    }
    (OUT / "comparison.json").write_text(json.dumps(comparison, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    (OUT / "baseline_editorial.md").write_text(editorial_markdown(base_ed, "Baseline Editorial QC"),
                                               encoding="utf-8")
    lines = [
        "# 视频升级前后对比（真实产物）", "",
        f"- 同一素材、同一 30s 竖屏目标",
        f"- Before：文件名顺序等长拼接（旧链路在 EDL 之后可产生的行为）",
        f"- After：工作流 `{wid}`（Story Brief → 选镜 → Storyboard/EDL → 粗剪门禁 → 精剪）", "",
        "| 指标 | Before | After |", "|---|---|---|",
        f"| 故事节点覆盖 | 0/7 | {comparison['after']['beats_covered']}/7 |",
        f"| 技术 QC | {comparison['before']['technical_qc']} | {comparison['after']['technical_qc']} |",
        f"| Editorial 总分 | {comparison['before']['editorial_score']} | {comparison['after']['editorial_score']} |",
        f"| Editorial 结论 | {comparison['before']['editorial_verdict']} | {comparison['after']['editorial_verdict']} |",
        f"| 可交付 | {comparison['before']['delivery_approved']} | {comparison['after']['delivery_approved']} |",
        f"| 每段有选择理由 | 否 | {'是' if comparison['improvement']['after_has_reasons'] else '否'} |", "",
        "## 分项", "",
        "| 维度 | Before | After |", "|---|---|---|",
    ]
    for name in comparison["after"]["dimensions"]:
        lines.append(f"| {name} | {comparison['before']['dimensions'].get(name)} | "
                     f"{comparison['after']['dimensions'].get(name)} |")
    lines += ["", f"- Before 成片：`{base_mp4}`",
              f"- After 成片：`{comparison['after']['video']}`",
              "", "> Before 是用于对比的朴素基线，不是旧版逐帧产物；它代表“没有叙事规划、按文件名等长拼接”的旧行为。"]
    (ROOT / "_reports" / "VIDEO_BEFORE_AFTER.md").write_text("\n".join(lines) + "\n",
                                                             encoding="utf-8")
    print(json.dumps(comparison, ensure_ascii=False, indent=2))
    return 0 if comparison["improvement"]["editorial_points"] > 20 else 2


if __name__ == "__main__":
    raise SystemExit(main())
