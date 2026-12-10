#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Integration tests for rights-aware degradation (scenarios A-E + swap/resume).

Every scenario runs the real scheduler and the real video pipeline on synthetic
owned fixtures.  Assertions target observable artifacts, not intentions:

A partial material failure   -> workflow succeeds, bad asset excluded
B unknown music              -> analyzed, withheld from the cut, publish blocked
C all assets restricted      -> BLOCKED, Story Brief / Storyboard / EDL preserved
D authorized material dir    -> SUCCEEDED and publish allowed
E unknown video assets       -> draft SUCCEEDED, publish blocked, project kept
F asset replacement          -> BLOCKED -> swap -> SUCCEEDED
G resume after persistence   -> PENDING -> SUCCEEDED
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / ".ksk" / "test_media"
RUNTIME = Path(tempfile.mkdtemp(prefix="ksk_degrade_"))
os.environ["KSK_RUNTIME_DIR"] = str(RUNTIME)
os.environ["KSK_DB"] = str(RUNTIME / "degrade.db")
sys.path.insert(0, str(ROOT))

from ksk_platform.config import resolve_ffmpeg, tool_env  # noqa: E402
from ksk_platform.orchestrator import Orchestrator  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def ensure_fixtures() -> None:
    if (FIXTURES / "interview").is_dir() and len(list((FIXTURES / "interview").glob("*.mp4"))) >= 8:
        return
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_video_fixtures.py"),
                    str(FIXTURES)], check=True, cwd=str(ROOT))


def stage(dest: Path, meta: dict | None, limit: int | None = None) -> list[str]:
    dest.mkdir(parents=True, exist_ok=True)
    files = sorted((FIXTURES / "interview").glob("*.mp4"))
    if limit:
        files = files[:limit]
    out = []
    for src in files:
        dst = dest / src.name
        shutil.copy2(src, dst)
        (dest / f"{src.stem}.json").write_text(
            json.dumps(meta if meta is not None else {"license_status": "owned"},
                       ensure_ascii=False), encoding="utf-8")
        out.append(str(dst))
    return out


def make_pulses(path: Path, seconds: float = 12.0, period: float = 0.5) -> None:
    expr = f"0.6*sin(2*PI*880*t)*lt(mod(t\\,{period})\\,0.05)"
    subprocess.run([resolve_ffmpeg(), "-y", "-v", "error", "-f", "lavfi",
                    "-i", f"aevalsrc={expr}:d={seconds}:s=22050",
                    "-c:a", "aac", "-b:a", "96k", str(path)],
                   check=True, env=tool_env())


def output(orch: Orchestrator, wid: str, task: str) -> dict:
    row = orch.store.get_task(f"{wid}__{task}")
    return (row or {}).get("output") or {}


def produce(orch: Orchestrator, materials: list[str], **kw) -> dict:
    goal = kw.pop("goal", "把访谈素材剪成10秒竖屏人物故事，突出冲突、行动和重新开始")
    return orch.video_produce(materials, goal, duration=10, aspect="9:16",
                              width=360, height=640, fps=24, video_type="interview",
                              platform="douyin", wait=True, max_workers=2, **kw)


def main() -> int:
    ensure_fixtures()
    tmp = RUNTIME / "media"
    tmp.mkdir(parents=True, exist_ok=True)
    orch = Orchestrator()

    # ---------------------------------------------------------------- A: partial
    owned = stage(tmp / "a_owned", {"license_status": "owned"})
    bad = tmp / "a_broken" / "broken.mp4"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(b"not a video at all")
    run = produce(orch, owned + [str(bad)])
    wid = run["workflow_id"]
    ingest = output(orch, wid, "video_ingest")
    check(run["status"] == "SUCCEEDED", f"A 部分素材损坏仍完成（{run['status']}）")
    check(len(ingest.get("analysis_errors") or []) == 1,
          "A 损坏素材记录为分析错误而不是终止任务")
    check(Path(output(orch, wid, "video_final")["video"]).exists(), "A 成片真实存在")

    # ---------------------------------------------------------------- B: music
    mix_dir = tmp / "b_owned"
    materials = stage(mix_dir, {"license_status": "owned"})
    track = tmp / "unknown_music.m4a"
    make_pulses(track)
    run = produce(orch, materials, music={"path": str(track)})
    wid = run["workflow_id"]
    music = output(orch, wid, "video_music")
    final_edl = output(orch, wid, "video_final")["edl"]
    publish = output(orch, wid, "video_publish")
    check(run["status"] == "SUCCEEDED", f"B 音乐授权不明不终止任务（{run['status']}）")
    check(music.get("ok") and music.get("beat_grid"), "B 保留音乐节拍分析结果")
    check(music.get("included_in_cut") is False, "B 未授权音乐不混入成片")
    check(final_edl.get("bgm") == {}, "B 成片 EDL 的 bgm 为空")
    check(publish.get("publish_allowed") is True,
          "B 未授权音乐未入片，因此不阻断成片发布")
    check((publish.get("music") or {}).get("included_in_cut") is False,
          "B 发布报告声明音乐未入片")
    check((publish.get("music") or {}).get("status") == "UNKNOWN",
          "B 发布报告单列音乐授权状态")

    # ------------------------------------------------------------ C: all blocked
    restricted = stage(tmp / "c_restricted", {"license_status": "restricted"})
    run = produce(orch, restricted)
    wid = run["workflow_id"]
    tasks = {t["task_id"].split("__", 1)[-1]: t for t in orch.store.list_tasks(wid)}
    story = output(orch, wid, "video_story")
    board = output(orch, wid, "video_storyboard")
    rough = output(orch, wid, "video_rough")
    check(run["status"] == "BLOCKED", f"C 全部受限时工作流 BLOCKED（{run['status']}）")
    check(tasks["video_story"]["status"] == "SUCCEEDED" and len(story["brief"]["beats"]) == 7,
          "C Story Brief 完整保留")
    check(board.get("plan_only") is True and board["edl"].get("mode") == "plan_only",
          "C Storyboard/EDL 以 plan_only 保留")
    check(rough.get("gap") is True and Path(rough["gap_report"]).exists(),
          "C 素材缺口报告落盘")
    check(tasks["video_final"]["status"] == "BLOCKED"
          and str(tasks["video_final"]["error"]).startswith("GAP:"),
          "C 渲染任务 BLOCKED 而不是 FAILED")
    check(output(orch, wid, "video_ingest")["summary"]["license_counts"]["RESTRICTED"] >= 8,
          "C 台账记录全部受限素材")

    # ------------------------------------------------------------ D: authorized
    authorized = stage(tmp / "d_authorized", {
        "license_status": "authorized", "license": "CC-BY-4.0",
        "source_url": "https://example.com/clips", "proof_url": "https://example.com/terms",
        "author": "test-fixtures",
    })
    run = produce(orch, authorized)
    wid = run["workflow_id"]
    publish = output(orch, wid, "video_publish")
    check(run["status"] == "SUCCEEDED", f"D 已授权素材正常剪辑（{run['status']}）")
    check(publish.get("publish_allowed") is True, "D 发布授权检查通过")
    check(publish.get("blocked_count") == 0, "D 无阻断素材")

    # ------------------------------------------------------------- E: unknown
    unknown = stage(tmp / "e_unknown", {})
    run = produce(orch, unknown)
    wid = run["workflow_id"]
    final = output(orch, wid, "video_final")
    editorial = output(orch, wid, "video_editorial_qc")["editorial_qc"]
    publish = output(orch, wid, "video_publish")
    check(run["status"] == "SUCCEEDED", f"E 授权不明素材可出草稿（{run['status']}）")
    check(len(final["edl"]["segments"]) >= 5, "E EDL 正常生成，授权不影响剪辑计划")
    check(editorial.get("rights", {}).get("publish_blocked"), "E 编辑报告标注发布阻断")
    check(editorial.get("delivery_approved") is True, "E 编辑质量仍可判定为可交付草稿")
    check(publish.get("publish_allowed") is False, "E 发布被阻止")
    check(Path(final["video"]).exists() and Path(publish["report_path"]).exists(),
          "E 成片与发布报告都保留")

    # --------------------------------------------------- F: replacement + resume
    blocked_dir = tmp / "f_blocked"
    blocked = stage(blocked_dir, {"license_status": "restricted"})
    run = produce(orch, blocked)
    wid = run["workflow_id"]
    check(run["status"] == "BLOCKED", "F 受限素材先 BLOCKED")
    replacement_dir = tmp / "f_owned"
    replacements = stage(replacement_dir, {"license_status": "owned"})
    mapping = {old: new for old, new in zip(blocked, replacements)}
    swapped = orch.replace_assets(wid, mapping)
    check(swapped["status"] == "SUCCEEDED", f"F 替换素材后恢复成功（{swapped['status']}）")
    final_out = output(orch, wid, "video_final")
    check(bool(final_out.get("video")) and Path(final_out["video"]).exists(),
          "F 替换后成片存在")

    # -------------------------------------------------------------- G: resume
    resume_dir = tmp / "g_owned"
    materials = stage(resume_dir, {"license_status": "owned"})
    payload = orch.start("把访谈素材剪成10秒竖屏人物故事", {
        "materials": materials, "duration": 10, "aspect": "9:16", "width": 240,
        "height": 426, "fps": 24, "video_type": "interview", "platform": "douyin"})
    wid = payload["workflow_id"]
    check(payload["status"] in ("PENDING", "READY"), "G 工作流已持久化未执行")
    resumed = orch.resume(wid, max_workers=2)
    check(resumed["status"] == "SUCCEEDED", f"G 断点恢复后成功（{resumed['status']}）")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_license_degrade: {checks} checks (A-E + replacement + resume)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
