"""Plan-only video entry for cross-agent workflows.

This capability never renders or publishes.  It turns a Design brief into a
structured production plan (beats, segment budget, material requirements) and
explicitly reports ``plan_only=True`` / ``status=PLAN_ONLY`` so no caller can
mistake it for a finished video.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

BEAT_WEIGHTS = (
    ("hook", "开场钩子", 0.15),
    ("problem", "问题与背景", 0.25),
    ("evidence", "证据与演示", 0.35),
    ("close", "结论与行动", 0.25),
)


def _sentences(text: str) -> list[str]:
    parts = [s.strip() for s in re.split(r"(?<=[。！？!?])\s+|(?<=\.)\s+", text or "")
             if s.strip()]
    return parts or [str(text or "").strip()[:200]]


def plan_from_brief_cap(input_data: dict, ctx) -> dict:
    brief = input_data.get("brief") or {}
    if not isinstance(brief, dict):
        brief = {}
    text = str(input_data.get("text") or brief.get("text") or "").strip()
    if not text:
        raise ValueError("video.plan_from_brief needs brief.text or text")
    title = str(input_data.get("title") or brief.get("title") or "情报视频计划")
    duration = max(10.0, float(input_data.get("duration") or 30))
    aspect = str(input_data.get("aspect") or "9:16")
    sentences = _sentences(text)

    segments = []
    cursor = 0.0
    for index, (beat, label, weight) in enumerate(BEAT_WEIGHTS):
        seg_duration = round(duration * weight, 1)
        if index == len(BEAT_WEIGHTS) - 1:
            seg_duration = round(duration - cursor, 1)
        start = round(cursor, 1)
        cursor = round(cursor + seg_duration, 1)
        evidence = sentences[index % len(sentences)] if sentences else ""
        segments.append({
            "beat": beat, "label": label,
            "start": start, "duration": seg_duration,
            "purpose": label,
            "visual_hint": "文字卡/数据图/演示片段（由素材验证后替换）",
            "evidence": evidence[:160],
        })

    materials = [
        "开场：与主题相关的原创或已授权画面",
        "证据段：图表/界面录屏/演示片段",
        "结尾：品牌或结论文字卡",
    ]
    report = {
        "schema": "video-plan-v1",
        "plan_only": True,
        "status": "PLAN_ONLY",
        "render": False,
        "title": title,
        "source": str(brief.get("source") or ""),
        "duration": duration,
        "aspect": aspect,
        "segments": segments,
        "materials_required": materials,
        "notes": "仅生成制作计划，未渲染、未发布；需素材验证与人工确认后才可进入剪辑链。",
    }
    out = ctx.output_dir("video_plan")
    path = out / "plan.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(path)
    return report
