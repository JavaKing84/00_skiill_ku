"""Intent recognition and capability planning.

Rule-based recognition is always available and is the source of truth for
parameter extraction.  A configured text model may refine the Story Brief, but
plans are validated against the executable registry before anything runs.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .registry import CapabilityRegistry

DOMAIN_SIGNALS = {
    "video": ["视频", "剪辑", "成片", "宣传片", "混剪", "竖屏", "横屏", "分镜", "镜头",
              "edl", "storyboard", "字幕", "配音", "bgm", "promo", "video"],
    "techradar": ["技术选型", "趋势", "开源项目", "情报", "调研", "radar", "tech radar"],
    "crawler": ["抓取", "采集", "爬取", "爬虫", "反爬", "批量下载", "登录态", "403", "429",
                "scrape", "crawl"],
    "design": ["ppt", "原型", "信息图", "设计", "deck", "封面", "海报"],
    "brief": ["网页简报", "研究简报", "正文简报", "抓取并生成", "抓取并渲染",
              "crawl and brief", "web brief"],
    "research_video": ["情报视频", "情报到视频", "情报选题", "技术情报做成视频",
                       "research video", "radar video"],
    "school": ["需求分析", "prd", "数据库设计", "课程", "论文"],
    "platform": ["插件", "能力", "健康检查", "任务状态", "工作流", "调度", "mcp", "platform"],
}


DOMAIN_ORDER = ["research_video", "brief", "video", "design", "techradar",
                "crawler", "school", "platform"]


def detect_intent(goal: str, inputs: dict | None = None) -> dict:
    inputs = inputs or {}
    text = (goal or "").lower()
    scores, evidence = {}, []
    for domain, words in DOMAIN_SIGNALS.items():
        hits = [w for w in words if w.lower() in text]
        if hits:
            scores[domain] = len(hits)
            evidence.append({"domain": domain, "hits": hits})
    domain = max(scores, key=lambda d: (scores[d], -DOMAIN_ORDER.index(d))) if scores else "generic"
    if domain == "generic" and inputs.get("materials"):
        domain = "video"
        evidence.append({"domain": "video", "hits": ["materials provided"]})
    action = "produce"
    if any(w in text for w in ("检查", "状态", "status", "健康")):
        action = "status"
    elif any(w in text for w in ("安装", "卸载", "升级", "更新", "install")):
        action = "manage"
    elif any(w in text for w in ("分析", "解析", "analyze")):
        action = "analyze"
    confidence = min(1.0, 0.3 + 0.15 * len(evidence))
    return {"domain": domain, "action": action, "confidence": round(confidence, 2),
            "evidence": evidence, "goal": goal}


def _extract_duration(goal: str, inputs: dict) -> float:
    if inputs.get("duration"):
        return float(inputs["duration"])
    m = re.search(r"(\d+(?:\.\d+)?)\s*(秒|s\b|sec\b|seconds?)", goal or "", re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*分钟", goal or "")
    if m:
        return float(m.group(1)) * 60
    return 30.0


def _extract_aspect(goal: str, inputs: dict) -> str:
    if inputs.get("aspect"):
        return str(inputs["aspect"])
    if any(w in (goal or "") for w in ("竖屏", "9:16", "抖音", "短视频", "vertical")):
        return "9:16"
    if any(w in (goal or "") for w in ("横屏", "16:9", "bilibili", "youtube", "宽屏")):
        return "16:9"
    if any(w in (goal or "") for w in ("方形", "1:1")):
        return "1:1"
    return "9:16"


def _extract_platform(goal: str, inputs: dict) -> str:
    if inputs.get("platform"):
        return str(inputs["platform"])
    text = (goal or "").lower()
    for name, keys in (("douyin", ["抖音", "douyin"]), ("wechat", ["视频号", "wechat"]),
                       ("bilibili", ["b站", "bilibili"]), ("xiaohongshu", ["小红书"]),
                       ("youtube", ["youtube"])):
        if any(k in text for k in keys):
            return name
    return ""


def _extract_materials(goal: str, inputs: dict) -> list[str]:
    if inputs.get("materials"):
        mats = inputs["materials"]
        return [mats] if isinstance(mats, str) else list(mats)
    paths = re.findall(r"(?:[A-Za-z]:[\\/]|~/|/)[^\s\"']+\.(?:mp4|mov|mkv|avi|webm|m4v)",
                       goal or "", re.I)
    return paths


def build_plan(intent: dict, inputs: dict, registry: CapabilityRegistry) -> dict:
    domain = intent["domain"]
    goal = intent["goal"]
    if domain == "video":
        return _video_plan(intent, inputs, registry)
    if domain == "crawler":
        return _crawler_plan(intent, inputs, registry)
    if domain == "techradar":
        return _techradar_plan(intent, inputs, registry)
    if domain == "design":
        return _design_plan(intent, inputs, registry)
    if domain == "brief":
        return _brief_plan(intent, inputs, registry)
    if domain == "research_video":
        return _research_video_plan(intent, inputs, registry)
    if domain == "school":
        raise ValueError("school 不在四大 Agent 产品范围内，未注册 runtime capability。")
    if domain == "platform":
        raise ValueError(
            "平台检查不是工作流：请直接用 `ksk doctor` / `ksk capabilities` "
            "或 MCP 的 ksk_doctor / ksk_capabilities（不创建空任务）。"
        )
    raise ValueError(f"无法为 domain={domain} 生成计划；请提供 materials 或明确业务域。")


def _require(registry: CapabilityRegistry, cap_id: str) -> None:
    cap = registry.get(cap_id)
    if not cap or not cap.executable:
        raise ValueError(f"capability '{cap_id}' is not registered as executable")
    if cap.status in {"BLOCKED", "FAIL", "DEPRECATED", "NOT_TESTED"}:
        raise ValueError(
            f"capability '{cap_id}' is registered but status={cap.status}; "
            f"do not plan it as if it were available"
        )


def _video_plan(intent: dict, inputs: dict, registry: CapabilityRegistry) -> dict:
    for cap_id in ("video.material_ingest", "video.story_brief", "video.music_analyze",
                   "video.shot_select", "video.storyboard", "video.rough_cut",
                   "video.review_revise", "video.final_render", "video.technical_qc",
                   "video.editorial_qc", "video.package", "video.publish_check"):
        _require(registry, cap_id)
    goal = intent["goal"]
    materials = _extract_materials(goal, inputs)
    if not materials:
        raise ValueError(
            "没有提供视频素材。素材搜索/下载需要已配置的采集后端；当前不伪造搜索结果。"
            "请通过 materials 传入本地文件。"
        )
    duration = _extract_duration(goal, inputs)
    aspect = _extract_aspect(goal, inputs)
    platform = _extract_platform(goal, inputs)
    video_type = str(inputs.get("video_type") or "").strip() or None
    try:
        from .video.storyboard import aspect_size
        default_w, default_h = aspect_size(aspect)
    except Exception:
        default_w, default_h = 1080, 1920
    review = inputs.get("review") or {}
    common = {
        "goal": goal,
        "materials": materials,
        "duration": duration,
        "aspect": aspect,
        "width": int(inputs.get("width") or default_w),
        "height": int(inputs.get("height") or default_h),
        "fps": int(inputs.get("fps") or 30),
        "platform": platform,
        "audience": inputs.get("audience", ""),
        "style": inputs.get("style", ""),
        "script": inputs.get("script", ""),
        "video_type": video_type,
        "bgm": inputs.get("bgm") or {},
        "music": inputs.get("music") or inputs.get("bgm") or {},
        "monetized": bool(inputs.get("monetized")),
        "review": review,
    }
    tasks = [
        _task("video_ingest", "video.material_ingest", "素材理解 + 授权台账", [],
              {"materials": {"$input": "materials"}, "parallel": 2},
              timeout=900,
              success="每个素材生成镜头/音频/授权档案；UNKNOWN 保留；受限素材只阻断该素材"),
        _task("video_story", "video.story_brief", "Story Brief 叙事策划", ["video_ingest"],
              {"profiles": {"$ref": "video_ingest.profiles"},
               "catalog": {"$ref": "video_ingest.catalog"},
               "goal": {"$input": "goal"}, "duration": {"$input": "duration"},
               "aspect": {"$input": "aspect"}, "platform": {"$input": "platform"},
               "audience": {"$input": "audience"}, "style": {"$input": "style"},
               "script": {"$input": "script"}, "video_type": {"$input": "video_type"}},
              timeout=600,
              success="输出主题/核心观点/叙事结构/情绪走向/逐节点目标时长"),
        _task("video_music", "video.music_analyze", "Music Analyzer 节拍与情绪", ["video_ingest"],
              {"music": {"$input": "music"}, "duration": {"$input": "duration"},
               "platform": {"$input": "platform"}},
              timeout=600,
              success="给出真实 BPM/节拍/能量分段；授权不足时只保留分析、不混入成片"),
        _task("video_select", "video.shot_select", "镜头选择与叙事匹配", ["video_story"],
              {"catalog": {"$ref": "video_story.catalog"}, "brief": {"$ref": "video_story.brief"},
               "goal": {"$input": "goal"}},
              timeout=600,
              success="每个镜头有评分、理由、故事职责与证据；禁止随机拼贴"),
        _task("video_storyboard", "video.storyboard", "Storyboard 与 EDL", ["video_select", "video_music"],
              {"brief": {"$ref": "video_story.brief"},
               "selection": {"$ref": "video_select.selection"},
               "aspect": {"$input": "aspect"},
               "bgm": {"$ref": "video_music.edl_bgm"},
               "beat_grid": {"$ref": "video_music.beat_grid"},
               "width": {"$input": "width"}, "height": {"$input": "height"},
               "fps": {"$input": "fps"}},
              timeout=300,
              success="Storyboard/EDL 可执行；有节拍网格时剪辑点对齐音乐；无素材时输出 plan_only"),
        _task("video_rough", "video.rough_cut", "低清粗剪与叙事门禁", ["video_storyboard"],
              {"goal": {"$input": "goal"},
               "profiles": {"$ref": "video_ingest.profiles"},
               "catalog": {"$ref": "video_story.catalog"},
               "brief": {"$ref": "video_story.brief"},
               "selection": {"$ref": "video_select.selection"},
               "storyboard": {"$ref": "video_storyboard.storyboard"},
               "edl": {"$ref": "video_storyboard.edl"},
               "revisions": 2},
              timeout=1200,
              success="粗剪可看懂；Editorial 核心分 >=64/80；不合格自动重排而非加特效"),
    ]
    if review:
        tasks.append(
            _task("video_revise", "video.review_revise", "按审片反馈重剪", ["video_rough", "video_story"],
                  {"selection": {"$ref": "video_rough.selection"},
                   "brief": {"$ref": "video_story.brief"},
                   "catalog": {"$ref": "video_story.catalog"},
                   "storyboard": {"$ref": "video_storyboard.storyboard"},
                   "edl": {"$ref": "video_rough.edl"},
                   "edl_path": {"$ref": "video_rough.edl_path"},
                   "storyboard_path": {"$ref": "video_storyboard.storyboard_path"},
                   "beat_grid": {"$ref": "video_music.beat_grid"},
                   "review": {"$input": "review"}},
                  timeout=600,
                  success="按结构化反馈执行替换/删除/伸缩；失败则保留原 EDL"),
        )
    final_source = "video_revise" if review else "video_rough"
    tasks += [
        _task("video_final", "video.final_render", "正式渲染", [final_source],
              {"edl": {"$ref": f"{final_source}.edl"}}, timeout=1800,
              success="渲染段与 EDL 完全一致；素材缺口时 BLOCKED 并保留计划"),
        _task("video_technical_qc", "video.technical_qc", "技术 QC", ["video_final"],
              {"video": {"$ref": "video_final.video"},
               "plan_json": {"$ref": "video_final.render_report_path"}},
              timeout=900,
              success="编码/画幅/时长/黑屏/静音/冻结/音量全部检查并给出 verdict"),
        _task("video_editorial_qc", "video.editorial_qc", "Editorial QC", ["video_final", "video_technical_qc"],
              {"edl": {"$ref": f"{final_source}.edl"},
               "storyboard": {"$ref": f"{final_source}.storyboard"},
               "selection": {"$ref": f"{final_source}.selection"},
               "brief": {"$ref": "video_story.brief"},
               "continuity": {"$ref": "video_rough.continuity"},
               "technical_qc": {"$ref": "video_technical_qc.technical_qc"},
               "profiles": {"$ref": "video_ingest.profiles"},
               "render_report": {"$ref": "video_final.render_report"}},
              timeout=300,
              success="叙事25/相关20/连续20/节奏15/声音10/技术10 共 100 分；授权不参与编辑评分"),
        _task("video_package", "video.package", "交付清单与授权摘要", ["video_final", "video_technical_qc",
                                                                     "video_editorial_qc", "video_rough"],
              {"video": {"$ref": "video_final.video"},
               "technical_qc": {"$ref": "video_technical_qc.technical_qc"},
               "editorial_qc": {"$ref": "video_editorial_qc.editorial_qc"},
               "storyboard_path": {"$ref": f"{final_source}.storyboard_path"},
               "edl_path": {"$ref": f"{final_source}.edl_path"},
               "rough_video": {"$ref": "video_rough.rough_video"},
               "contact_sheet": {"$ref": "video_rough.contact_sheet"},
               "rough_gate": {"$ref": "video_rough.gate"},
               "license_ledger": {"$ref": "video_ingest.license_ledger"},
               "excluded_assets": {"$ref": "video_ingest.excluded_assets"}},
              timeout=300,
              success="交付报告含成片哈希、技术/Editorial 结论、授权摘要、Token 与费用"),
        _task("video_publish", "video.publish_check", "发布前授权检查", ["video_package", "video_music",
                                                                    "video_final"],
              {"edl": {"$ref": f"{final_source}.edl"},
               "license_ledger": {"$ref": "video_ingest.license_ledger"},
               "music": {"$ref": "video_music"},
               "platform": {"$input": "platform"},
               "monetized": {"$input": "monetized"}},
              timeout=300,
              success="逐素材给出发布判定；阻止发布但保留成片/EDL/QC 工程"),
    ]
    return {"workflow_type": "video", "intent": intent, "inputs": common, "tasks": tasks,
            "notes": ["默认停在人工审核；不自动公开发布。",
                      "素材授权只阻断受限用途，不终止 Story Brief/Storyboard/EDL。"]}


def _task(task_id: str, cap: str, name: str, deps: list[str], input_data: dict,
          timeout: float = 600, success: str = "", approval: bool = False,
          optional: bool = False) -> dict:
    return {
        "task_id": task_id, "capability_id": cap, "name": name, "depends_on": deps,
        "input": input_data, "timeout_sec": timeout, "approval_required": approval,
        "optional": optional, "success_criteria": success,
        "retry_policy": {"max_retries": 1, "backoff_sec": 1.0},
    }


def _crawler_plan(intent: dict, inputs: dict, registry: CapabilityRegistry) -> dict:
    _require(registry, "crawler.extract_any")
    url = inputs.get("url") or ""
    file = inputs.get("file") or ""
    if file:
        file = str(Path(file).expanduser().resolve())
    if not url and not file:
        raise ValueError("crawler 需要 url 或 file")
    return {
        "workflow_type": "crawler", "intent": intent,
        "tasks": [_task("crawl_article", "crawler.extract_any", "正文抽取（SSR/SPA）", [],
                        {"url": url, "file": file,
                         "wait_ms": int(inputs.get("wait_ms", 5000))}, timeout=150,
                        success="返回结构化正文；SPA 走真实浏览器，验证码返回 NEEDS_HUMAN")],
    }


def _techradar_plan(intent: dict, inputs: dict, registry: CapabilityRegistry) -> dict:
    source = str(inputs.get("source") or "").lower()
    if source in ("github", "github_issues", "stackoverflow", "reddit", "folo"):
        cap_id = f"techradar.collect_{source}"
        _require(registry, cap_id)
        params = {k: {"$input": k} for k in
                  ("query", "limit", "tags", "subreddit", "base_url", "token_url", "db")
                  if inputs.get(k) not in (None, "", [])}
        return {
            "workflow_type": "techradar", "intent": intent,
            "tasks": [_task("radar_collect", cap_id, f"采集 {source} 情报", [],
                            params, timeout=120,
                            success="真实请求数据源并写入本地 SQLite；计数可核查")],
        }
    _require(registry, "techradar.query")
    from .techradar import db_status
    status = db_status(create=False)
    if not status["exists"] or status["entries"] == 0:
        raise ValueError(
            "capability 'techradar.query' needs an initialized database with entries; "
            "run `ksk techradar init` and a collector first")
    payload = {"text": inputs.get("text") or intent["goal"],
               "limit": int(inputs.get("limit", 10))}
    for key in ("tags", "since", "until", "order", "engine"):
        if inputs.get(key) not in (None, "", []):
            payload[key] = {"$input": key}
    return {
        "workflow_type": "techradar", "intent": intent,
        "tasks": [_task("radar_query", "techradar.query", "情报检索", [],
                        payload, timeout=120,
                        success="返回真实 SQLite 行；零命中如实声明")],
    }


def _design_plan(intent: dict, inputs: dict, registry: CapabilityRegistry) -> dict:
    _require(registry, "design.huashu_status")
    _require(registry, "design.huashu_render_check")
    html = str(inputs.get("html") or "")
    content = str(inputs.get("html_content") or "")
    if not html and not content:
        raise ValueError("design 任务需要 html（本地文件路径）或 html_content")
    return {
        "workflow_type": "design", "intent": intent,
        "inputs": {"html": html, "html_content": content,
                   "bundle": str(inputs.get("bundle") or ""),
                   "width": int(inputs.get("width", 1440)),
                   "height": int(inputs.get("height", 900)),
                   "min_body": int(inputs.get("min_body", 14))},
        "tasks": [
            _task("design_status", "design.huashu_status", "花叔 Design 技能包校验", [],
                  {"bundle": {"$input": "bundle"}}, timeout=120,
                  success="276 个纳管文件哈希一致、SKILL.md 3.4.2、MIT LICENSE"),
            _task("design_render", "design.huashu_render_check", "真实浏览器渲染与视觉检查",
                  ["design_status"],
                  {"html": {"$input": "html"},
                   "html_content": {"$input": "html_content"},
                   "width": {"$input": "width"},
                   "height": {"$input": "height"},
                   "min_body": {"$input": "min_body"}}, timeout=180,
                  success="headless Chrome 截图 + 标题/视口/字号/alt/控制台/空白页检查"),
        ],
        "notes": ["设计能力来自本地纳管的 huashu-design v3.4.2，不重写 SKILL.md。",
                  "design_lint.py 需要 Playwright；未安装时在报告中标记 BLOCKED_OPTIONAL。"],
    }


def _brief_plan(intent: dict, inputs: dict, registry: CapabilityRegistry) -> dict:
    """Cross-agent workflow: 01_crawler -> 03_design (article -> HTML brief)."""
    _require(registry, "crawler.article_json")
    _require(registry, "design.brief_render")
    url = inputs.get("url") or ""
    file = inputs.get("file") or ""
    if file:
        file = str(Path(file).expanduser().resolve())
    if not url and not file:
        raise ValueError("brief 任务需要 url 或 file（Crawler 输入）")
    return {
        "workflow_type": "brief", "intent": intent,
        "inputs": {"url": url, "file": file, "engine": inputs.get("engine", "auto"),
                   "title": inputs.get("title", ""),
                   "width": int(inputs.get("width", 1440)),
                   "height": int(inputs.get("height", 900)),
                   "min_body": int(inputs.get("min_body", 14))},
        "tasks": [
            _task("crawl_article", "crawler.article_json", "Crawler 抽取正文", [],
                  {"url": {"$input": "url"}, "file": {"$input": "file"},
                   "engine": {"$input": "engine"}}, timeout=150,
                  success="返回完整正文、引擎与字数，正文非空"),
            _task("design_brief", "design.brief_render", "Design 生成并校验简报",
                  ["crawl_article"],
                  {"article": {"$ref": "crawl_article"},
                   "title": {"$input": "title"},
                   "width": {"$input": "width"},
                   "height": {"$input": "height"},
                   "min_body": {"$input": "min_body"}}, timeout=180,
                  success="生成 brief.html，headless Chrome 截图且 verdict=PASS"),
        ],
        "notes": ["跨 Agent DAG：01_crawler 输出经 $ref 传给 03_design。",
                  "正文来自真实抓取/本地 HTML，不编造内容。"],
    }


def _research_video_plan(intent: dict, inputs: dict,
                         registry: CapabilityRegistry) -> dict:
    """Four-agent DAG: 04_techradar -> 01_crawler -> 03_design -> 02_video."""
    for cap in ("techradar.collect_github", "crawler.extract_any",
                "design.brief_render", "video.plan_from_brief"):
        _require(registry, cap)
    query = str(inputs.get("query") or "").strip()
    if not query:
        raise ValueError("research_video 需要 query（TechRadar 采集关键词）")
    return {
        "workflow_type": "research_video", "intent": intent,
        "inputs": {"query": query, "limit": int(inputs.get("limit", 3)),
                   "base_url": inputs.get("base_url", ""), "db": inputs.get("db", ""),
                   "duration": float(inputs.get("duration", 30)),
                   "aspect": str(inputs.get("aspect", "9:16")),
                   "wait_ms": int(inputs.get("wait_ms", 5000))},
        "tasks": [
            _task("radar_collect", "techradar.collect_github", "TechRadar 采集情报", [],
                  {k: {"$input": k} for k in ("query", "limit", "base_url", "db")
                   if inputs.get(k) not in (None, "", [])}, timeout=120,
                  success="真实请求 GitHub Search 并写入 SQLite，返回 top_url"),
            _task("crawl_article", "crawler.extract_any", "Crawler 获取相关资料",
                  ["radar_collect"],
                  {"url": {"$ref": "radar_collect.top_url"},
                   "wait_ms": {"$input": "wait_ms"}}, timeout=150,
                  success="返回结构化正文；SPA 自动走真实浏览器"),
            _task("design_brief", "design.brief_render", "Design 生成情报简报",
                  ["crawl_article"],
                  {"article": {"$ref": "crawl_article"}, "title": {"$ref": "crawl_article.title"},
                   "width": 1440, "height": 900, "min_body": 14}, timeout=180,
                  success="生成 brief.html 并通过 Chrome 检查"),
            _task("video_plan", "video.plan_from_brief", "Video 生成制作计划",
                  ["design_brief"],
                  {"brief": {"$ref": "design_brief"},
                   "duration": {"$input": "duration"},
                   "aspect": {"$input": "aspect"}}, timeout=60,
                  success="输出 PLAN_ONLY 计划；不渲染、不发布、不伪造成片"),
        ],
        "notes": ["四 Agent 链路：04 TechRadar → 01 Crawler → 03 Design → 02 Video。",
                  "Video 节点只产出 plan_only 计划，明确 render=false。"],
    }
