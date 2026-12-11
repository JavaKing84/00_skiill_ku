#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""60-second production test: montage structure -> EDL -> rough -> final -> QC.

Uses only locally generated synthetic fixtures (declared USER_OWNED in their
sidecars), so the run is reproducible and contains no third-party footage.
This is the pipeline record for the 60s target, not a unit test.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / ".ksk" / "test_media"
RUNTIME = Path(tempfile.mkdtemp(prefix="ksk_60s_"))
os.environ["KSK_RUNTIME_DIR"] = str(RUNTIME)
os.environ["KSK_DB"] = str(RUNTIME / "video60.db")
sys.path.insert(0, str(ROOT))

from ksk_platform.orchestrator import Orchestrator  # noqa: E402
from ksk_platform.video.materials import media_info  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def ensure_fixtures() -> None:
    groups = ["promo", "interview", "narrative"]
    if (FIXTURES / "manifest.json").exists() and all(
            len(list((FIXTURES / g).glob("*.mp4"))) >= 8 for g in groups):
        return
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_video_fixtures.py"),
                    str(FIXTURES)], check=True, cwd=str(ROOT))


def main() -> int:
    ensure_fixtures()
    materials = sorted(str(p) for p in FIXTURES.glob("*/*.mp4"))
    orch = Orchestrator()
    started = time.time()
    run = orch.video_produce(
        materials,
        "把故事素材剪成60秒竖屏电影混剪：情绪建立、主题铺陈、冲突推进、积累、高潮、收束",
        duration=60, aspect="9:16", width=360, height=640, fps=24,
        video_type="montage", platform="douyin", wait=True, max_workers=2,
    )
    elapsed = round(time.time() - started, 1)
    wid = run["workflow_id"]
    print(json.dumps({"workflow_id": wid, "status": run["status"], "seconds": elapsed},
                     ensure_ascii=False))
    check(run["status"] == "SUCCEEDED", f"60s 工作流成功（{run['status']}, {elapsed}s）")
    if run["status"] != "SUCCEEDED":
        print("FAIL", [{"task": t["task_id"], "status": t["status"], "error": t["error"]}
                       for t in run["tasks"]])
        return 2

    get = lambda tid: orch.store.get_task(f"{wid}__{tid}")["output"]  # noqa: E731
    final = get("video_final")
    tech = get("video_technical_qc")["technical_qc"]
    editorial = get("video_editorial_qc")["editorial_qc"]
    package = get("video_package")["manifest"]
    rough = get("video_rough")
    brief = get("video_story")["brief"]
    board = get("video_storyboard")
    publish = get("video_publish")
    ingest = get("video_ingest")
    edl = final["edl"]
    video = Path(final["video"])
    info = media_info(video)

    check(video.exists() and video.stat().st_size > 200_000,
          f"成片存在且体积合理（{video.stat().st_size if video.exists() else 0} bytes）")
    check(abs(float(info["duration"]) - 60.0) <= 1.0,
          f"成片时长 {info['duration']}s ≈ 60s")
    check((info["width"], info["height"]) == (360, 640), f"画幅 {info['width']}x{info['height']}")
    check(tech.get("verdict") == "PASS", f"技术 QC={tech.get('verdict')}")
    check(editorial.get("total_score", 0) >= 80,
          f"Editorial {editorial.get('total_score')}/100")
    check(len(brief["beats"]) == 6, f"叙事节点 {len(brief['beats'])} 个（montage 结构）")
    check(len(edl["segments"]) >= 8, f"EDL 镜头数 {len(edl['segments'])}")
    check(abs(float(edl["validation"]["total_duration"]) - 60) <= 0.6,
          f"EDL 总时长 {edl['validation']['total_duration']}s")
    check(len(board["storyboard"]["rows"]) == len(edl["segments"]),
          "Storyboard 与 EDL 段数一致")
    check(all(s.get("reason") for s in edl["segments"]), "每个镜头都有选中理由")
    check(all(s.get("score", 0) > 0 for s in edl["segments"]), "每个镜头都有可解释评分")
    check(rough.get("approved") is True, "粗剪叙事门禁通过")
    check(Path(rough["rough_video"]).exists() and Path(rough["contact_sheet"]).exists(),
          "粗剪与联系表落盘")
    check(package.get("video_sha256") == final["render_report"].get("sha256")
          or bool(package.get("video_sha256")), "交付清单记录成片哈希")
    check(ingest["summary"]["license_counts"].get("USER_OWNED", 0) >= 8,
          f"授权台账 USER_OWNED={ingest['summary']['license_counts'].get('USER_OWNED')}")
    check(publish.get("publish_allowed") is True, "发布前授权检查通过")
    check(not editorial.get("hard_gates", {}).get("failed"),
          f"Editorial 无硬门禁: {editorial.get('hard_gates')}")
    check(final["render_report"].get("edl_match", {}).get("ok") is True,
          "渲染与 EDL 一致")

    report = {
        "workflow_id": wid,
        "status": run["status"],
        "elapsed_sec": elapsed,
        "video": str(video),
        "video_bytes": video.stat().st_size,
        "duration": info["duration"],
        "resolution": f"{info['width']}x{info['height']}",
        "segments": len(edl["segments"]),
        "beats": len(brief["beats"]),
        "technical": tech.get("verdict"),
        "editorial": editorial.get("total_score"),
        "editorial_verdict": editorial.get("verdict"),
        "rough_attempts": rough.get("attempts"),
        "publish_allowed": publish.get("publish_allowed"),
        "license_counts": ingest["summary"]["license_counts"],
        "workspace": str(orch.store.db_path.parent),
    }
    out = ROOT / "_reports" / "archive" / "VIDEO_60S_RUN.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"RECORD: {out}")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_video_60s: {checks} checks, {elapsed}s wall time")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
