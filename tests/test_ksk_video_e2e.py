#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""End-to-end test: 3 material types -> Story Brief -> EDL -> rough -> final -> QC.

Fixtures are generated locally with FFmpeg (owned synthetic assets).  The test
asserts real files, real QC verdicts, EDL/render consistency and delivery gates.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIXTURES = ROOT / ".ksk" / "test_media"


def ensure_fixtures() -> None:
    manifest = FIXTURES / "manifest.json"
    groups = ["promo", "interview", "narrative"]
    if manifest.exists() and all(len(list((FIXTURES / g).glob("*.mp4"))) >= 8 for g in groups):
        return
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_video_fixtures.py"),
                    str(FIXTURES)], check=True, cwd=str(ROOT))


def main() -> int:
    ensure_fixtures()
    failures = []
    results = []
    with tempfile.TemporaryDirectory() as td:
        os.environ["KSK_RUNTIME_DIR"] = td
        os.environ["KSK_DB"] = str(Path(td) / "e2e.db")
        # config reads env at import time
        from ksk_platform.orchestrator import Orchestrator

        cases = [
            ("promo", "制作14秒竖屏科技产品宣传片，突出快和省"),
            ("interview", "把访谈素材剪成14秒竖屏人物故事，突出低谷、行动和重新开始"),
            ("narrative", "把故事素材剪成14秒竖屏叙事短片，情绪从平静到冲突再到收束"),
        ]
        for group, goal in cases:
            materials = sorted(str(p) for p in (FIXTURES / group).glob("*.mp4"))
            orch = Orchestrator()
            run = orch.video_produce(materials, goal, duration=14, aspect="9:16",
                                     width=360, height=640, fps=24,
                                     video_type=group, platform="douyin", wait=True)
            wid = run["workflow_id"]
            if run.get("status") != "SUCCEEDED":
                failures.append(f"{group}: workflow {run.get('status')} {wid}")
                continue
            get = lambda tid: orch.store.get_task(f"{wid}__{tid}")["output"]  # noqa: E731
            final = get("video_final")
            tech = get("video_technical_qc")["technical_qc"]
            ed = get("video_editorial_qc")["editorial_qc"]
            pkg = get("video_package")["manifest"]
            rough = get("video_rough")
            story = get("video_story")["brief"]
            sb = get("video_storyboard")["storyboard"]
            edl = final["edl"]
            video = Path(final["video"])
            if not video.exists() or video.stat().st_size < 10_000:
                failures.append(f"{group}: final video missing/small")
            if tech.get("verdict") != "PASS":
                failures.append(f"{group}: technical QC {tech.get('verdict')} "
                                f"{[f['message'] for f in tech.get('findings', [])]}")
            if not ed.get("delivery_approved") or ed.get("total_score", 0) < 80:
                failures.append(f"{group}: editorial {ed.get('total_score')} {ed.get('verdict')} "
                                f"{ed.get('hard_gates')}")
            if not pkg.get("delivery_approved"):
                failures.append(f"{group}: package not approved")
            if not final["render_report"].get("edl_match", {}).get("ok"):
                failures.append(f"{group}: EDL/render mismatch")
            if not Path(rough["rough_video"]).exists():
                failures.append(f"{group}: rough cut missing")
            if not Path(rough["contact_sheet"]).exists():
                failures.append(f"{group}: contact sheet missing")
            if len(sb["rows"]) != len(edl["segments"]):
                failures.append(f"{group}: storyboard/EDL count mismatch")
            if not story.get("beats"):
                failures.append(f"{group}: story brief has no beats")
            if not pkg.get("video_sha256"):
                failures.append(f"{group}: missing video hash")
            manifest_path = Path(get("video_package")["manifest_path"])
            report_path = Path(get("video_package")["report_path"])
            if not manifest_path.exists() or not report_path.exists():
                failures.append(f"{group}: delivery artifacts missing")
            results.append({
                "case": group, "workflow_id": wid, "video": str(video),
                "technical": tech.get("verdict"), "editorial": ed.get("total_score"),
                "editorial_verdict": ed.get("verdict"),
                "segments": len(edl["segments"]),
                "beats": len(story["beats"]),
                "rough_attempts": rough.get("attempts"),
                "bytes": video.stat().st_size,
            })

    if results:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    if failures:
        print("FAIL", failures)
        return 2
    print("PASS test_ksk_video_e2e: 3/3 cases, technical PASS, editorial >=80, delivery approved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
