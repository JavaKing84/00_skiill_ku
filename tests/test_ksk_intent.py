#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Intent recognition + capability planning tests (real runtime code).

Unlike the legacy static rule check, this suite exercises
``ksk_platform.planner.detect_intent`` / ``build_plan`` against the live
capability registry: a goal must produce a multi-step DAG, and unavailable
business domains must fail loudly instead of pretending to be planned.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.orchestrator import Orchestrator  # noqa: E402
from ksk_platform.planner import build_plan, detect_intent  # noqa: E402

failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        failures.append(msg)
    print(("PASS " if cond else "FAIL ") + msg)


def main() -> int:
    orch = Orchestrator()

    # 1) 用户给出的真实例句：不能只命中文档，必须产出 11 步 DAG
    goal = "帮我找一段适合制作科技产品宣传片的视频素材，剪辑成30秒竖屏视频。"
    intent = detect_intent(goal, {"materials": ["/tmp/owned-sample.mp4"]})
    check(intent["domain"] == "video", f"意图命中 video（实际 {intent['domain']}）")
    plan = build_plan(intent, {"materials": ["/tmp/owned-sample.mp4"]}, orch.registry)
    tasks = plan["tasks"]
    check(len(tasks) == 11, f"视频计划生成 11 个任务（实际 {len(tasks)}）")
    ids = [t["task_id"] for t in tasks]
    expected = ["video_ingest", "video_story", "video_music", "video_select",
                "video_storyboard", "video_rough", "video_final", "video_technical_qc",
                "video_editorial_qc", "video_package", "video_publish"]
    check(ids == expected, f"任务顺序符合导演链路：{ids}")
    deps = {t["task_id"]: t["depends_on"] for t in tasks}
    check(deps["video_story"] == ["video_ingest"], "Story 依赖素材理解")
    check(deps["video_storyboard"] == ["video_select", "video_music"],
          "Storyboard 依赖选镜与音乐分析")
    check(deps["video_rough"] == ["video_storyboard"], "粗剪依赖 EDL")
    check(deps["video_publish"] == ["video_package", "video_music", "video_final"],
          "发布检查依赖交付、音乐与成片")
    check(deps["video_editorial_qc"] == ["video_final", "video_technical_qc"],
          "Editorial QC 依赖成片与技术 QC")
    check(plan["inputs"]["duration"] == 30, f"时长抽取为 30（实际 {plan['inputs']['duration']}）")
    check(plan["inputs"]["aspect"] == "9:16", f"画幅抽取为 9:16（实际 {plan['inputs']['aspect']}）")
    check(all(t.get("success_criteria") for t in tasks), "每个任务都有成功标准")
    check(all(t.get("capability_id", "").startswith("video.") for t in tasks),
          "每个任务绑定已注册的 video 能力")

    # 2) 爬虫意图 → 单步正文抽取
    crawl_goal = "抓取这个网站的数据，保存正文"
    ci = detect_intent(crawl_goal, {"url": "https://example.com/a"})
    check(ci["domain"] == "crawler", f"意图命中 crawler（实际 {ci['domain']}）")
    cp = build_plan(ci, {"url": "https://example.com/a"}, orch.registry)
    check([t["task_id"] for t in cp["tasks"]] == ["crawl_article"], "爬虫计划为正文抽取")

    # 3) 情报域：库未初始化时明确失败；库就绪时应生成真实查询计划
    ti = detect_intent("帮我看看最近的开源项目趋势")
    check(ti["domain"] == "techradar", f"意图命中 techradar（实际 {ti['domain']}）")
    from ksk_platform.techradar import db_status
    status = db_status(create=False)
    if not status["exists"] or status["entries"] == 0:
        try:
            build_plan(ti, {}, orch.registry)
            check(False, "techradar 缺库时不应生成可执行计划")
        except ValueError as exc:
            check("techradar.query" in str(exc), f"techradar 计划被注册表拒绝：{exc}")
    else:
        tp = build_plan(ti, {}, orch.registry)
        check([t["task_id"] for t in tp["tasks"]] == ["radar_query"]
              and tp["tasks"][0]["capability_id"] == "techradar.query",
              f"techradar 库就绪时生成真实查询计划（entries={status['entries']}）")

    # 4) design 已恢复：缺 html 显式拒绝，给 html_content 则生成两步 DAG；
    #    求职域已退出产品范围，不再有 domain 与计划。
    di = detect_intent("做一份产品 PPT")
    check(di["domain"] == "design", f"意图命中 design（实际 {di['domain']}）")
    try:
        build_plan(di, {}, orch.registry)
        check(False, "design 缺 html 时不应生成计划")
    except ValueError as exc:
        check("html" in str(exc), f"design 缺 html 被拒绝：{exc}")
    dp = build_plan(di, {"html_content": "<html lang='zh'><title>t</title></html>"},
                    orch.registry)
    check([t["task_id"] for t in dp["tasks"]] == ["design_status", "design_render"],
          f"design 计划为校验→渲染两步（实际 {[t['task_id'] for t in dp['tasks']]}）")

    ji = detect_intent("帮我优化简历并投递岗位")
    check(ji["domain"] not in ("jobsearch", "boss"),
          f"求职域已退出产品范围，不再被识别（实际 {ji['domain']}）")
    try:
        build_plan(ji, {}, orch.registry)
        check(False, "jobsearch 不应生成计划")
    except ValueError as exc:
        check("无法为 domain" in str(exc), f"求职请求不生成计划：{exc}")

    # 5) 普通请求不误触发工作流
    gi = detect_intent("翻译这段普通文本")
    check(gi["domain"] == "generic", f"普通请求 domain=generic（实际 {gi['domain']}）")
    try:
        build_plan(gi, {}, orch.registry)
        check(False, "generic 不应生成计划")
    except ValueError:
        check(True, "generic 请求不创建工作流")

    # 6) 安装/升级类动词被识别为 manage，而不是生产任务
    mi = detect_intent("升级视频剪辑模块")
    check(mi["action"] == "manage", f"管理动作识别为 manage（实际 {mi['action']}）")

    if failures:
        print(f"FAILED {len(failures)}:")
        for f in failures:
            print("  -", f)
        return 2
    print("PASS test_ksk_intent: 意图识别/11 步视频 DAG/缺库拒绝/未迁移域拒绝/generic 不误触发")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
