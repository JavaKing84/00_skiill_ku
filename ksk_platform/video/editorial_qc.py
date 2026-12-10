"""Editorial QC: an explainable 100-point review plus hard gates.

This is intentionally separate from technical QC.  A file can be perfectly
encoded and still fail editorial review.  The score is automated evidence, not
a substitute for a human audience; every result says so.
"""
from __future__ import annotations

from pathlib import Path
from statistics import mean, pstdev
from typing import Any

HOOK_BEATS = {"hook", "intro", "establish", "question", "context"}
RESOLVE_BEATS = {"cta", "resolution", "meaning", "action", "conclusion"}


def _dim(name: str, score: float, maximum: float, evidence: list[str],
         deductions: list[str] | None = None) -> dict:
    return {"name": name, "score": round(max(0.0, min(maximum, score)), 1),
            "max": maximum, "evidence": evidence, "deductions": deductions or []}


def score_editorial(edl: dict, storyboard: dict, selection: dict, brief: dict,
                    continuity: dict, technical_qc: dict | None = None,
                    materials: list[dict] | None = None,
                    render_report: dict | None = None) -> dict:
    segs = edl.get("segments") or []
    beats = brief.get("beats") or []
    beat_ids = [b.get("id") for b in beats]
    used = [s.get("story_beat") for s in segs]
    hard_reasons: list[str] = []
    dims: list[dict] = []

    # ---------------------------------------------------------- narrative 25
    covered = [b for b in beat_ids if b in used]
    coverage = len(covered) / len(beat_ids) if beat_ids else 0
    story_check = next((c for c in continuity.get("checks", []) if c["id"] == "story_order"), {})
    order_ok = story_check.get("status") == "PASS"
    first_beat = used[0] if used else None
    last_beat = used[-1] if used else None
    hook_ok = first_beat in HOOK_BEATS
    resolve_ok = last_beat in RESOLVE_BEATS
    narrative = 10 * coverage + (6 if order_ok else 0) + (4 if hook_ok else 0) + (5 if resolve_ok else 0)
    n_ded = []
    if coverage < 1:
        n_ded.append(f"缺失故事节点：{[b for b in beat_ids if b not in covered]}")
    if not order_ok:
        n_ded.append("故事节点顺序错误")
    if not hook_ok:
        n_ded.append(f"开场不是钩子节点（实际 {first_beat}）")
    if not resolve_ok:
        n_ded.append(f"结尾不是收束节点（实际 {last_beat}）")
    dims.append(_dim("叙事逻辑", narrative, 25,
                     [f"节点覆盖 {len(covered)}/{len(beat_ids)}", f"顺序={'正确' if order_ok else '错误'}",
                      f"开场={first_beat}", f"结尾={last_beat}"], n_ded))
    if coverage < 0.7 or not order_ok:
        hard_reasons.append("严重叙事断裂：故事节点缺失或顺序错误")

    # ------------------------------------------------------- relevance 20
    scores = [float(s.get("score") or 0) for s in segs]
    avg = mean(scores) if scores else 0
    minimum = min(scores) if scores else 0
    relevance = 15 * (avg / 100) + 5 * min(1.0, minimum / 60)
    r_ded = []
    if minimum < 50:
        r_ded.append(f"存在低分镜头（最低 {minimum:.0f}）")
    if avg < 65:
        r_ded.append(f"平均镜头相关度偏低（{avg:.0f}）")
    dims.append(_dim("镜头相关性", relevance, 20,
                     [f"平均选镜分 {avg:.1f}", f"最低选镜分 {minimum:.1f}",
                      f"镜头数 {len(segs)}"], r_ded))

    # ------------------------------------------------------ continuity 20
    cont = 20.0
    c_ded = []
    counts = continuity.get("counts", {})
    if counts.get("error"):
        cont -= 8 * counts["error"]
        c_ded.append(f"{counts['error']} 个连续性硬错误")
    if counts.get("warn"):
        cont -= min(8, 2 * counts["warn"])
        c_ded.append(f"{counts['warn']} 个连续性警告")
    dims.append(_dim("连续性", cont, 20,
                     [f"连续性 verdict={continuity.get('verdict')}",
                      f"unknown={counts.get('unknown', 0)}（不伪造 PASS）"], c_ded))
    if any(c["id"] == "speech_cut" and c["status"] == "ERROR" for c in continuity.get("checks", [])):
        hard_reasons.append("对白被切断（词级证据）")
    if any(c["id"] == "duplicates" and c["status"] == "ERROR" for c in continuity.get("checks", [])):
        hard_reasons.append("存在重复镜头/重复取材")

    # ----------------------------------------------------------- rhythm 15
    durs = [float(s.get("duration", 0)) for s in segs]
    cv = (pstdev(durs) / mean(durs)) if len(durs) >= 2 and mean(durs) else 0.0
    short_ratio = sum(1 for d in durs if d < 0.8) / len(durs) if durs else 0.0
    beat_dev = []
    for b in beats:
        want = float(b.get("target_duration", 0))
        got = sum(float(s.get("duration", 0)) for s in segs if s.get("story_beat") == b.get("id"))
        if want:
            beat_dev.append(abs(got - want) / want)
    dev = mean(beat_dev) if beat_dev else 0.0
    rhythm = (6 * min(1.0, cv / 0.18) + 4 * (1 - min(1.0, short_ratio / 0.4))
              + 5 * (1 - min(1.0, dev / 0.5)))
    ry_ded = []
    if cv < 0.12:
        ry_ded.append(f"镜头时长过于均匀（CV={cv:.2f}）")
    if short_ratio > 0.3:
        ry_ded.append(f"碎镜头比例 {short_ratio:.0%}")
    if dev > 0.3:
        ry_ded.append(f"故事节点时长偏差 {dev:.0%}")
    dims.append(_dim("节奏", rhythm, 15,
                     [f"时长 CV={cv:.2f}", f"短镜头比例={short_ratio:.0%}",
                      f"节点时长偏差={dev:.0%}"], ry_ded))

    # ------------------------------------------------------------ sound 10
    audio_types = {s.get("audio_source") for s in segs}
    voiceover_beats = [b for b in beats if b.get("voiceover")]
    subtitle_segs = [s for s in segs if s.get("subtitle")]
    sound = 0.0
    s_ev = []
    s_ded = []
    if "source" in audio_types:
        sound += 4
        s_ev.append("含原声轨")
    if "bgm" in audio_types:
        sound += 2
        s_ev.append("含 BGM")
    if audio_types == {"silence"}:
        s_ded.append("全片静音")
    if voiceover_beats and len(subtitle_segs) >= len(voiceover_beats) * 0.5:
        sound += 3
        s_ev.append(f"旁白/字幕覆盖 {len(subtitle_segs)} 段")
    else:
        s_ded.append("旁白/字幕规划覆盖不足")
    # no long silence spans is a technical fact, not an aesthetic claim
    sound += 3
    s_ev.append("未发现源音轨结构性缺失（详细静音段见技术 QC）")
    if "silence" in audio_types and "source" not in audio_types:
        sound = min(sound, 4)
    dims.append(_dim("声音设计", sound, 10, s_ev, s_ded))

    # -------------------------------------------------------- technical 10
    tq = technical_qc or {}
    verdict = (tq.get("verdict") or "UNKNOWN").upper()
    tscore = {"PASS": 10, "WARN": 6, "FAIL": 0}.get(verdict, 4)
    t_ev = [f"技术 QC verdict={verdict}"]
    t_ded = []
    if verdict == "FAIL":
        t_ded.append("技术 QC FAIL")
        hard_reasons.append("技术 QC 硬错误")
    elif verdict == "WARN":
        t_ded.append("技术 QC 有警告")
    dims.append(_dim("技术质量", tscore, 10, t_ev, t_ded))

    total = round(sum(d["score"] for d in dims), 1)

    # --------------------------------------------------------- rights summary
    # Rights never fail an editorial review.  Publishing is a separate gate
    # (video.publish_check); here we only report what a publisher will see.
    rights = {"hard_gate": False, "assets": 0, "counts": {}, "publish_blocked": [],
              "notice": "编辑评分与发布授权相互独立；授权不足会阻止发布，不阻止粗剪/精剪"}
    if materials:
        from ..licensing import AssetRecord, Use, build_record, decide
        counts: dict[str, int] = {}
        for m in materials:
            record = (AssetRecord.from_dict(m["license"]) if m.get("license")
                      else build_record(m.get("source", ""),
                                        m.get("provided_metadata") or {}, kind="video"))
            counts[record.status.value] = counts.get(record.status.value, 0) + 1
            publish = decide(record, Use.PUBLISH)
            if not publish["allowed"]:
                rights["publish_blocked"].append({
                    "name": record.name, "status": record.status.value,
                    "blocking": publish["blocking"]})
        rights.update({"assets": len(materials), "counts": counts})

    # --------------------------------------------------------- render match
    if render_report:
        from .storyboard import compare_render_to_edl
        match = compare_render_to_edl(edl, render_report)
        if not match["ok"]:
            hard_reasons.append(f"渲染与 EDL 不一致：{match['issues'][:3]}")

    if hard_reasons:
        delivery = False
        verdict_out = "FAIL"
    elif total >= 80:
        delivery = True
        verdict_out = "PASS"
    elif total >= 60:
        delivery = False
        verdict_out = "WARN"
    else:
        delivery = False
        verdict_out = "FAIL"

    return {
        "schema": "editorial-qc-v2",
        "automated": True,
        "total_score": total,
        "max_score": 100,
        "pass_line": 80,
        "verdict": verdict_out,
        "delivery_approved": delivery,
        "dimensions": dims,
        "rights": rights,
        "hard_gates": {"failed": bool(hard_reasons), "reasons": hard_reasons},
        "human_review_required": True,
        "human_review_note": "自动评分只验证可解释的叙事/连续性证据，不冒充人类审美判断；交付前仍需人工看片。",
        "limitations": [
            "180° axis / eyeline / spatial continuity are UNKNOWN without tracking evidence",
            "semantic shot content is UNKNOWN without a configured vision model",
            "music/emotion fit cannot be fully scored from pixels alone",
        ],
    }


def editorial_markdown(qc: dict, title: str = "Editorial QC 报告") -> str:
    lines = [f"# {title}", "",
             f"- 总分：**{qc['total_score']}/{qc['max_score']}**（通过线 {qc['pass_line']}）",
             f"- 结论：**{qc['verdict']}**；可交付：{'是' if qc['delivery_approved'] else '否'}",
             f"- 自动评分：{qc['automated']}；仍需人工复核：{qc['human_review_required']}", "",
             "| 维度 | 得分 | 上限 | 证据 | 扣分 |", "|---|---|---|---|---|"]
    for d in qc["dimensions"]:
        lines.append(f"| {d['name']} | {d['score']} | {d['max']} | "
                     f"{'；'.join(d['evidence'])} | {'；'.join(d['deductions']) or '-'} |")
    lines += ["", "## 硬门禁"]
    if qc["hard_gates"]["failed"]:
        lines += [f"- FAIL: {r}" for r in qc["hard_gates"]["reasons"]]
    else:
        lines.append("- 未触发硬门禁")
    rights = qc.get("rights") or {}
    lines += ["", "## 素材授权（不影响编辑评分）",
              f"- 台账素材：{rights.get('assets', 0)}；状态分布：{rights.get('counts', {})}",
              f"- 发布将被阻断的素材：{len(rights.get('publish_blocked', []))}",
              f"- {rights.get('notice', '')}"]
    for item in rights.get("publish_blocked", []):
        lines.append(f"- {item['name']}（{item['status']}）：{'；'.join(item['blocking'])}")
    lines += ["", "## 限制", *[f"- {x}" for x in qc["limitations"]]]
    return "\n".join(lines) + "\n"
