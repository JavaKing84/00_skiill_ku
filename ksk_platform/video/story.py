"""Story-first direction: narrative structures, beats and duration allocation.

The video pipeline never jumps from a material list to FFmpeg.  Every job first
gets a Story Brief.  A rule-based planner always works; when a configured text
model exists it may refine the brief, but its JSON is validated and falls back
on failure.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

TYPES = ("promo", "interview", "documentary", "explainer", "montage", "generic")

STRUCTURES: dict[str, dict] = {
    "promo": {
        "name": "宣传片：Hook → 痛点 → 亮相 → 价值 → 场景 → 强化 → CTA",
        "beats": [
            ("hook", "钩子", 0.10, "用最强画面或结果制造注意", "观众为什么停下？",
             "建立悬念", "surprise", {"motion": ["fast", "medium"], "lighting": ["bright", "normal"]},
             "强音效/一句钩子旁白", "开场 3 秒内出现结果或冲突"),
            ("pain", "痛点", 0.15, "呈现目标用户正在经历的问题", "这和我有什么关系？",
             "从钩子落到具体问题", "tension", {"shot_scale": ["近景", "中景", "UNKNOWN"], "lighting": ["dark", "low_key", "normal"]},
             "环境声压低/旁白点题", "让观众认出自己的处境"),
            ("reveal", "产品亮相", 0.14, "给出解决方案的第一次完整呈现", "解决办法是什么？",
             "承接痛点给出答案", "relief", {"motion": ["medium", "slow"], "lighting": ["bright", "normal"]},
             "音乐进入/产品音效", "产品/服务主体清晰可见"),
            ("value", "核心价值", 0.23, "用可感知的细节证明价值", "它到底能带来什么？",
             "从亮相进入证据", "confidence", {"shot_scale": ["特写", "近景", "UNKNOWN"], "lighting": ["bright", "normal"]},
             "旁白解释 + 音乐铺底", "至少一个具体功能或收益"),
            ("scenario", "使用场景", 0.15, "把价值放进真实使用情境", "我在什么场景用？",
             "从价值进入生活", "aspiration", {"motion": ["medium"], "lighting": ["normal", "bright"]},
             "环境声/人物声", "出现使用者或使用动作"),
            ("proof", "价值强化", 0.12, "用对比、数据或口碑强化可信度", "凭什么相信？",
             "从场景回到证据", "trust", {"shot_scale": ["中景", "近景", "UNKNOWN"]},
             "旁白/字幕数据", "一个可信证据"),
            ("cta", "行动号召", 0.11, "给出明确的下一步", "现在做什么？",
             "收束并引导行动", "resolve", {"motion": ["slow", "static"], "lighting": ["bright", "normal"]},
             "音乐收束/品牌音", "品牌或行动信息完整"),
        ],
    },
    "interview": {
        "name": "人物故事：介绍 → 背景 → 冲突 → 行动 → 转折 → 结果 → 收束",
        "beats": [
            ("intro", "人物介绍", 0.12, "让观众认识人物与处境", "这是谁？",
             "建立人物", "curiosity", {"shot_scale": ["特写", "近景", "UNKNOWN"]},
             "人物原声/环境声", "人物身份与目标"),
            ("background", "背景", 0.16, "交代人物从哪里来", "他为什么在这里？",
             "补足前史", "calm", {"motion": ["slow", "static"]},
             "旁白/环境声", "关键背景事实"),
            ("conflict", "冲突", 0.20, "呈现阻力与代价", "他遇到了什么？",
             "制造张力", "tension", {"shot_scale": ["近景", "中景", "UNKNOWN"]},
             "人物原声", "一个具体冲突"),
            ("action", "行动", 0.20, "展示人物如何应对", "他做了什么？",
             "推进故事", "determination", {"motion": ["medium", "fast"]},
             "动作声/音乐推进", "关键行动"),
            ("turn", "转折", 0.14, "给出改变方向的事件或认知", "发生了什么变化？",
             "完成转折", "surprise", {"motion": ["medium"], "lighting": ["normal", "bright"]},
             "音乐变化/人物原声", "转折点"),
            ("result", "结果", 0.10, "交代行动带来的结果", "最后怎样了？",
             "回收冲突", "relief", {"shot_scale": ["近景", "中景", "UNKNOWN"]},
             "人物原声/环境声", "结果事实"),
            ("resolution", "情绪收束", 0.08, "留出余味或点题", "这意味着什么？",
             "收束主题", "reflection", {"motion": ["slow", "static"]},
             "音乐收束/留白", "一句主题句"),
        ],
    },
    "documentary": {
        "name": "纪录片：背景 → 发展 → 证据 → 冲突 → 意义",
        "beats": [
            ("context", "背景建立", 0.15, "建立时间、地点与议题", "我们在看什么？",
             "建立世界", "calm", {"motion": ["slow", "static"]}, "环境声/旁白", "背景事实"),
            ("development", "事件发展", 0.25, "按时间推进事件", "发生了什么？",
             "推进事实", "curiosity", {"motion": ["medium"]}, "旁白/现场声", "事件链"),
            ("evidence", "证据与细节", 0.25, "用细节与证据支撑", "证据是什么？",
             "建立可信度", "trust", {"shot_scale": ["特写", "近景", "UNKNOWN"]}, "现场声/采访", "可核查证据"),
            ("conflict", "冲突或转变", 0.15, "呈现矛盾与转折", "问题在哪里？",
             "制造张力", "tension", {"motion": ["medium", "fast"]}, "音乐推进", "冲突点"),
            ("meaning", "结果与意义", 0.20, "回应议题并给出意义", "这意味着什么？",
             "收束主题", "reflection", {"motion": ["slow"]}, "旁白/音乐收束", "结论与意义"),
        ],
    },
    "explainer": {
        "name": "知识科普：问题 → 误区 → 原理 → 例子 → 结论 → 行动",
        "beats": [
            ("question", "问题", 0.10, "提出观众关心的问题", "这和我的困惑有什么关系？",
             "建立问题", "curiosity", {"motion": ["medium"], "lighting": ["bright", "normal"]}, "提问旁白", "问题清晰"),
            ("misconception", "误区", 0.15, "指出常见错误认知", "我原来错在哪？",
             "制造认知冲突", "tension", {"shot_scale": ["近景", "中景", "UNKNOWN"]}, "旁白", "一个误区"),
            ("principle", "原理", 0.25, "用可理解的方式解释机制", "为什么会这样？",
             "给出解释", "confidence", {"motion": ["slow", "medium"]}, "旁白 + 图示", "核心机制"),
            ("example", "例子", 0.25, "用具体例子验证原理", "能举个例子吗？",
             "落到实例", "clarity", {"shot_scale": ["特写", "近景", "UNKNOWN"]}, "旁白/现场声", "一个可验证例子"),
            ("conclusion", "结论", 0.15, "回收问题给出结论", "所以结论是什么？",
             "完成解释", "resolve", {"motion": ["slow"], "lighting": ["bright", "normal"]}, "旁白收束", "结论"),
            ("action", "行动建议", 0.10, "给观众可执行的下一步", "我能做什么？",
             "引导行动", "confidence", {"motion": ["static", "slow"]}, "旁白/字幕", "一条行动建议"),
        ],
    },
    "montage": {
        "name": "电影混剪：情绪建立 → 主题铺陈 → 冲突推进 → 积累 → 高潮 → 收束",
        "beats": [
            ("establish", "情绪建立", 0.15, "建立基调与空间", "这是怎样的世界？",
             "建立氛围", "mystery", {"motion": ["slow", "static"], "lighting": ["dark", "low_key"]}, "环境声/低音乐", "基调"),
            ("theme", "主题铺陈", 0.20, "引入人物与主题", "故事关于什么？",
             "铺陈主题", "calm", {"shot_scale": ["近景", "中景", "UNKNOWN"]}, "音乐主题", "主题意象"),
            ("conflict", "冲突推进", 0.20, "推进矛盾", "冲突在哪里？",
             "制造张力", "tension", {"motion": ["medium", "fast"]}, "音乐推进", "冲突"),
            ("build", "情绪积累", 0.20, "通过镜头递进积累情绪", "情绪要去哪？",
             "积累势能", "anticipation", {"motion": ["medium", "fast"]}, "音乐递进", "情绪阶梯"),
            ("climax", "高潮", 0.15, "释放情绪", "最高点是什么？",
             "释放", "catharsis", {"motion": ["fast"], "lighting": ["bright", "normal"]}, "音乐高潮/强音效", "情绪峰值"),
            ("resolution", "留白或收束", 0.10, "留白、回声或主题收束", "看完留下什么？",
             "收束", "reflection", {"motion": ["static", "slow"]}, "音乐收束/留白", "余味"),
        ],
    },
    "generic": {
        "name": "通用叙事：钩子 → 背景 → 发展 → 高潮 → 收束",
        "beats": [
            ("hook", "钩子", 0.12, "抓住注意力", "为什么看下去？", "建立注意", "curiosity",
             {"motion": ["medium", "fast"]}, "钩子声画", "注意点"),
            ("context", "背景", 0.20, "交代必要背景", "发生了什么？", "建立理解", "calm",
             {"motion": ["slow", "medium"]}, "旁白/环境声", "背景"),
            ("development", "发展", 0.30, "推进信息或事件", "接下来呢？", "推进", "interest",
             {"motion": ["medium"]}, "旁白/现场声", "发展"),
            ("climax", "高潮", 0.22, "给出最重要的信息或情绪", "重点是什么？", "强化", "catharsis",
             {"motion": ["fast", "medium"], "lighting": ["bright", "normal"]}, "音乐推进", "核心信息"),
            ("resolution", "收束", 0.16, "完成表达", "留下什么？", "收束", "resolve",
             {"motion": ["slow", "static"]}, "音乐收束", "结尾"),
        ],
    },
}

TYPE_KEYWORDS = {
    "promo": ["宣传片", "广告", "产品", "品牌", "推广", "promo", "commercial", "cta"],
    "interview": ["访谈", "采访", "人物", "讲解", "口播", "interview", "talking head"],
    "documentary": ["纪录片", "纪实", "观察", "documentary"],
    "explainer": ["科普", "知识", "解释", "教程", "原理", "explainer", "how to"],
    "montage": ["混剪", "电影", "剪辑", "montage", "trailer", "mv"],
}


def infer_video_type(goal: str, provided: str | None = None) -> tuple[str, list[str]]:
    aliases = {"narrative": "montage", "story": "montage", "people": "interview",
               "talking-head": "interview", "product": "promo", "ad": "promo"}
    if provided:
        provided = aliases.get(provided.strip().lower(), provided.strip().lower())
    if provided and provided in TYPES:
        return provided, [f"explicit type: {provided}"]
    text = (goal or "").lower()
    scores = {}
    evidence = []
    for vtype, words in TYPE_KEYWORDS.items():
        hits = [w for w in words if w.lower() in text]
        scores[vtype] = len(hits)
        if hits:
            evidence.append(f"{vtype}:{','.join(hits)}")
    best = max(scores, key=scores.get) if scores else "generic"
    if scores.get(best, 0) == 0:
        best = "generic"
    return best, evidence or ["no strong type signal; generic narrative"]


def _split_script(script: str) -> list[str]:
    if not script:
        return []
    parts = re.split(r"(?<=[。！？.!?；;])\s*|\n+", script)
    return [p.strip() for p in parts if p.strip()]


def _allocate(total: float, props: list[float], minimum: float = 0.8) -> list[float]:
    total = max(float(total), minimum * len(props))
    raw = [total * p for p in props]
    vals = [round(max(minimum, v), 1) for v in raw]
    diff = round(total - sum(vals), 1)
    if diff:
        # Fix rounding on the largest beat, then clamp to minimum.
        idx = max(range(len(vals)), key=lambda i: vals[i])
        vals[idx] = round(max(minimum, vals[idx] + diff), 1)
    # final exact adjustment
    diff = round(total - sum(vals), 2)
    if abs(diff) >= 0.05:
        vals[-1] = round(vals[-1] + diff, 2)
    return vals


def build_story_brief(goal: str, *, video_type: str | None = None, duration: float = 30.0,
                      audience: str = "", style: str = "", platform: str = "",
                      script: str = "", aspect: str = "",
                      material_catalog: list[dict] | None = None,
                      router: Any = None, workflow_id: str | None = None,
                      task_id: str | None = None) -> dict:
    vtype, type_evidence = infer_video_type(goal, video_type)
    structure = STRUCTURES[vtype]
    durations = _allocate(float(duration), [b[2] for b in structure["beats"]])
    lines = _split_script(script)
    beats = []
    cursor = 0
    for i, (bid, stage, prop, purpose, question, connection, emotion,
            visual, audio, info) in enumerate(structure["beats"]):
        line = ""
        if lines:
            take = max(1, round(len(lines) * prop)) if i < len(structure["beats"]) - 1 else len(lines) - cursor
            line = " ".join(lines[cursor:cursor + take]).strip()
            cursor += take
        beats.append({
            "id": bid,
            "stage": stage,
            "target_duration": durations[i],
            "purpose": purpose,
            "audience_question": question,
            "why_watch": question,
            "connection": connection,
            "desired_emotion": emotion,
            "required_visual": visual,
            "required_audio": audio,
            "information": info,
            "voiceover": line,
            "transition_hint": "cut" if i < len(structure["beats"]) - 1 else "fade_out",
        })
    brief = {
        "schema": "story-brief-v2",
        "video_type": vtype,
        "narrative_structure": structure["name"],
        "theme": goal,
        "core_message": _core_message(goal, vtype),
        "audience": audience or "general short-video audience",
        "style": style or "clear, cinematic, no decorative noise",
        "platform": platform or "unspecified",
        "target_duration": round(float(duration), 2),
        "aspect": aspect,
        "emotional_arc": [b["desired_emotion"] for b in beats],
        "beats": beats,
        "constraints": [
            "Every shot must serve a beat; no random beauty montage.",
            "Never repeat a shot just to fill time.",
            "Do not cut inside a spoken sentence or a visible action.",
            "Unknown visual semantics must stay UNKNOWN, not invented.",
        ],
        "type_evidence": type_evidence,
        "planner": "rule_based",
        "material_catalog_size": len(material_catalog or []),
    }
    if router is not None:
        refined = _try_llm_refine(brief, goal, router, workflow_id, task_id,
                                  material_catalog or [])
        if refined:
            brief.update(refined)
            brief["planner"] = "llm_refined"
    brief["validation"] = validate_story_brief(brief)
    return brief


def _core_message(goal: str, vtype: str) -> str:
    cleaned = re.sub(r"^(帮我|请|制作|剪辑|做|生成|一个|一段)+", "", goal or "").strip()
    if not cleaned:
        return "用一个清晰的叙事完成表达"
    templates = {
        "promo": "让观众记住：{g}",
        "interview": "通过一个人的经历回答：{g}",
        "documentary": "呈现事实并回答：{g}",
        "explainer": "让观众理解：{g}",
        "montage": "用情绪与画面回应：{g}",
        "generic": "讲清楚：{g}",
    }
    return templates.get(vtype, templates["generic"]).format(g=cleaned)


def _try_llm_refine(brief: dict, goal: str, router: Any, workflow_id: str | None,
                    task_id: str | None, material_catalog: list[dict]) -> dict | None:
    catalog = [
        {"source": Path(s.get("source", "")).name, "shot": s.get("shot_id"),
         "duration": s.get("duration"), "scale": s.get("shot_scale"),
         "motion": s.get("motion_label"), "light": s.get("lighting"),
         "tags": s.get("tags", [])[:5]}
        for s in material_catalog
    ][:30]
    prompt = (
        "你是视频导演。基于给定目标与素材，返回严格 JSON（不要 Markdown），结构为 "
        '{"core_message":str,"beats":[{"id":str,"stage":str,"purpose":str,'
        '"audience_question":str,"why_watch":str,"connection":str,"desired_emotion":str,'
        '"required_visual":{},"required_audio":str,"information":str}],'
        '"emotional_arc":[str]}。必须保留原有 beat 数量与 id，不得编造素材中不存在的画面事实。'
        f"\n目标：{goal}\n视频类型：{brief['video_type']}\n时长：{brief['target_duration']}s\n"
        f"素材目录：{json.dumps(catalog, ensure_ascii=False)}"
    )
    try:
        result = router.complete("text.planning", [{"role": "user", "content": prompt}],
                                 json_mode=True, workflow_id=workflow_id, task_id=task_id,
                                 max_tokens=1800)
        text = result.get("text")
        if not text:
            return None
        data = json.loads(text)
        if not isinstance(data.get("beats"), list):
            return None
        by_id = {b["id"]: b for b in brief["beats"]}
        for nb in data["beats"]:
            if nb.get("id") in by_id:
                for key in ("purpose", "audience_question", "why_watch", "connection",
                            "desired_emotion", "required_audio", "information"):
                    if isinstance(nb.get(key), str) and nb[key].strip():
                        by_id[nb["id"]][key] = nb[key].strip()
                if isinstance(nb.get("required_visual"), dict):
                    by_id[nb["id"]]["required_visual"] = nb["required_visual"]
        out = {"core_message": data.get("core_message") or brief["core_message"]}
        if isinstance(data.get("emotional_arc"), list):
            out["emotional_arc"] = [str(x) for x in data["emotional_arc"]]
        out["llm_usage"] = result.get("usage")
        out["llm_cost_usd"] = result.get("cost_usd", 0.0)
        return out
    except Exception:
        return None


def validate_story_brief(brief: dict) -> dict:
    issues = []
    beats = brief.get("beats") or []
    if not beats:
        issues.append("no beats")
    total = sum(float(b.get("target_duration", 0)) for b in beats)
    if abs(total - float(brief.get("target_duration", 0))) > 0.5:
        issues.append(f"beat durations sum {total:.2f}s != target {brief.get('target_duration')}s")
    required = ("id", "stage", "purpose", "why_watch", "connection", "desired_emotion",
                "required_visual", "required_audio", "information")
    for b in beats:
        missing = [k for k in required if not b.get(k)]
        if missing:
            issues.append(f"beat {b.get('id')} missing {missing}")
    return {"ok": not issues, "issues": issues, "beat_count": len(beats),
            "beat_duration_sum": round(total, 2)}
