#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Semantic layer tests: provenance, UNOBSERVED honesty, provider failure and
selector use of observed semantics.  No rule output is relabelled as vision.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.config import resolve_ffmpeg, tool_env  # noqa: E402
from ksk_platform.video.pipeline import material_ingest  # noqa: E402
from ksk_platform.video.selector import score_shot  # noqa: E402
from ksk_platform.video.semantics import analyze_semantics  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


class FakeVision:
    name = "fake_vision"

    def __init__(self, fail: bool = False):
        self.fail = fail

    def describe_shot(self, shot, frames, hint):
        if self.fail:
            raise RuntimeError("vision service 503")
        return {"description": "雨夜里的城市街道，人物在奔跑",
                "subjects": ["人物", "街道"], "actions": ["奔跑"],
                "setting": "城市街道", "emotion": "紧张", "confidence": 0.72,
                "_model": "fake-vision-v1"}


def profile() -> dict:
    return {"source": "/tmp/a.mp4", "shots": [
        {"shot_id": "a:S01", "duration": 2.0, "shot_scale": "wide",
         "evidence": {"frames": ["/tmp/missing.jpg"]}},
        {"shot_id": "a:S02", "duration": 2.0, "shot_scale": "close",
         "evidence": {"frames": []}},
    ]}


def main() -> int:
    # 1) no provider -> UNOBSERVED, no invented description
    sem = analyze_semantics(profile())
    check(sem["status"] == "UNOBSERVED" and sem["counts"]["observed"] == 0,
          "no provider -> UNOBSERVED")
    entry = sem["shots"]["a:S01"]
    check(entry["provenance"] == "none" and entry["description"] is None,
          "unobserved fields are null, not guessed")
    check("no vision provider" in entry["reason"], "reason explains the gap")

    # 2) provider -> OBSERVED with provenance
    sem = analyze_semantics(profile(), provider=FakeVision())
    check(sem["status"] == "OBSERVED" and sem["counts"]["observed"] == 2,
          f"fake provider observations counted ({sem['counts']})")
    entry = sem["shots"]["a:S01"]
    check(entry["provenance"] == "vision_model" and entry["model"] == "fake-vision-v1",
          "provenance points at the vision model")
    check(entry["confidence"] == 0.72 and entry["subjects"] == ["人物", "街道"],
          "structured fields are preserved")

    # 3) provider failure is an error, not a silent UNOBSERVED success
    sem = analyze_semantics(profile(), provider=FakeVision(fail=True))
    check(sem["status"] == "ERROR" and sem["counts"]["error"] == 2,
          "provider failure is recorded as ERROR")
    check(sem["shots"]["a:S01"]["description"] is None, "error does not fabricate content")

    # 4) selector uses semantics only when OBSERVED
    shot = {"shot_id": "x:S01", "source": "/tmp/x.mp4", "duration": 2.0,
            "shot_scale": "wide", "motion_score": 0.1, "quality_score": 0.8,
            "brightness": 0.5, "tags": [], "evidence": {"frames": []}}
    beat = {"id": "B1", "stage": "conflict", "purpose": "城市 奔跑 冲突",
            "emotion": "紧张", "target_duration": 2.0}
    observed = {**shot, "semantic": {"status": "OBSERVED",
                                     "description": "雨夜城市街道 人物奔跑",
                                     "subjects": ["人物"], "actions": ["奔跑"],
                                     "setting": "城市", "emotion": "紧张"}}
    plain = {**shot, "semantic": {"status": "UNOBSERVED"}}
    s_obs = score_shot(observed, beat, None, {}, ["城市"])
    s_plain = score_shot(plain, beat, None, {}, ["城市"])
    check(s_obs["breakdown"]["semantic"] > 0 and s_obs["total"] > s_plain["total"],
          f"observed semantics raises the score ({s_obs['total']} vs {s_plain['total']})")
    check(any("语义命中" in r for r in s_obs["reasons"]), "reason names the semantic match")
    check(s_plain["breakdown"]["semantic"] == 0, "unobserved shots get no semantic bonus")

    # 5) end-to-end through material_ingest with a real 2s clip
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        clip = ws / "clip.mp4"
        subprocess.run([resolve_ffmpeg(), "-y", "-v", "error", "-f", "lavfi",
                        "-i", "color=c=blue:s=320x240:d=2", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(clip)], check=True, env=tool_env())
        (ws / "clip.json").write_text(json.dumps({"license_status": "owned"}),
                                      encoding="utf-8")

        class Ctx:
            workflow_id = "wf"
            task_id = "t"
            workspace = ws / "workspace"
            router = None

            def __init__(self): self.extras = {"vision_provider": FakeVision()}

            def output_dir(self, name):
                p = self.workspace / name
                p.mkdir(parents=True, exist_ok=True)
                return p

        result = material_ingest({"materials": [str(clip)], "goal": "城市奔跑"}, Ctx())
        check(result["semantics"] and result["semantics"][0]["status"] == "OBSERVED",
              f"ingest reports OBSERVED semantics: {result.get('semantics')}")
        check(all(s["semantic"]["status"] == "OBSERVED" for s in result["catalog"]),
              "catalog shots carry semantic observations")
        check(all(s["semantic"]["provenance"] == "vision_model" for s in result["catalog"]),
              "catalog provenance is the vision model")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_video_semantics: {checks} checks (unobserved/fake/failure/selector/ingest)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
