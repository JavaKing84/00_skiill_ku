#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rights-state unit tests: statuses, use-level gates, no-inference guards,
policy-override stripping, ledger persistence, music analysis and publish gate.

These are unit-level (no full render) so they run fast and isolate the policy
from the scheduler; the integration scenarios live in test_ksk_license_degrade.py.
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
from ksk_platform.licensing import (AssetRecord, LicenseLedger, LicenseStatus, Use,  # noqa: E402
                                    build_record, decide, strip_policy_overrides)
from ksk_platform.video.music import analyze_music  # noqa: E402
from ksk_platform.video.pipeline import music_analyze_cap, publisher_cap, review_revise_cap  # noqa: E402
from ksk_platform.video.publish import check_publish  # noqa: E402
from ksk_platform.video.revision import apply_review  # noqa: E402
from ksk_platform.video.selector import select_shots  # noqa: E402
from ksk_platform.video.story import build_story_brief  # noqa: E402
from ksk_platform.video.storyboard import build_edl, build_storyboard  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


class Ctx:
    def __init__(self, root: Path):
        self.workflow_id = "wf_test"
        self.task_id = "task_test"
        self.workspace = root

    def output_dir(self, name: str) -> Path:
        p = self.workspace / name
        p.mkdir(parents=True, exist_ok=True)
        return p


def make_pulses(path: Path, seconds: float = 12.0, period: float = 0.5) -> None:
    expr = (f"0.6*sin(2*PI*880*t)*lt(mod(t\\,{period})\\,0.05)")
    subprocess.run([resolve_ffmpeg(), "-y", "-v", "error", "-f", "lavfi",
                    "-i", f"aevalsrc={expr}:d={seconds}:s=22050",
                    "-c:a", "aac", "-b:a", "96k", str(path)],
                   check=True, env=tool_env())


def shot(name: str, idx: int, dur: float = 4.0, tags: list[str] | None = None) -> dict:
    return {
        "shot_id": f"{name}:S{idx:02d}", "source": str(Path("/tmp") / f"{name}.mp4"),
        "start": 0.0, "end": dur, "duration": dur, "shot_scale": "UNKNOWN",
        "scale_confidence": 0.0, "motion_score": 0.05, "motion_label": "medium",
        "brightness": 0.5, "lighting": "normal", "color_temperature": "neutral",
        "quality_score": 0.7, "face_area_ratio": None, "tags": tags or [],
        "unknowns": [], "evidence": {"frames": []},
        "media": {"width": 640, "height": 360, "has_audio": True},
    }


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ksk_license_unit_"))
    ctx = Ctx(tmp)

    # ---------------------------------------------------------- status mapping
    check(build_record("/tmp/a.mp4", {"license_status": "owned"}).status is LicenseStatus.USER_OWNED,
          "owned -> USER_OWNED")
    check(build_record("/tmp/a.mp4", {"license_status": "cleared",
                                      "license": "CC-BY-4.0",
                                      "source_url": "https://example.com/a"}).status
          is LicenseStatus.AUTHORIZED, "cleared + named license + source -> AUTHORIZED")
    check(build_record("/tmp/a.mp4", {"license": "CC0-1.0"}).status is LicenseStatus.CC0,
          "CC0 text -> CC0")
    check(build_record("/tmp/a.mp4", {"license": "All rights reserved"}).status
          is LicenseStatus.RESTRICTED, "all rights reserved -> RESTRICTED")
    check(build_record("/tmp/a.mp4", {}).status is LicenseStatus.UNKNOWN,
          "no metadata -> UNKNOWN")

    # --------------------------------------------------- no-inference guardrails
    provider_only = build_record("/tmp/a.mp4", {"provider": "pexels", "site": "pexels.com"})
    check(provider_only.status is LicenseStatus.UNKNOWN,
          "provider/site name alone never grants a license")
    free_only = build_record("/tmp/a.mp4", {"license": "free download 免费下载"})
    check(free_only.status is LicenseStatus.UNKNOWN,
          "'free download' is not a redistribution license")
    no_proof = build_record("/tmp/a.mp4", {"license_status": "authorized",
                                           "license": "Commercial license"})
    check(no_proof.status is LicenseStatus.LICENSE_REQUIRED,
          "AUTHORIZED without license/proof link is downgraded")
    check(any("downgraded" in w for w in no_proof.warnings), "downgrade is warned")

    # -------------------------------------------------------- use-level gates
    unknown = build_record("/tmp/u.mp4", {})
    check(decide(unknown, Use.DRAFT)["allowed"], "UNKNOWN may be drafted")
    check(not decide(unknown, Use.PUBLISH)["allowed"], "UNKNOWN may not be published")
    restricted = build_record("/tmp/r.mp4", {"license_status": "restricted"})
    check(not decide(restricted, Use.DRAFT)["allowed"], "RESTRICTED excluded from the edit")
    check(decide(restricted, Use.ANALYZE)["allowed"], "RESTRICTED may still be analyzed")
    owned = build_record("/tmp/o.mp4", {"license_status": "owned"})
    check(decide(owned, Use.PUBLISH)["allowed"], "USER_OWNED publish allowed")
    check(decide(owned, Use.COMMERCIAL_PUBLISH)["allowed"], "USER_OWNED commercial publish allowed")
    cc0 = build_record("/tmp/c.mp4", {"license": "CC0"})
    check(decide(cc0, Use.COMMERCIAL_PUBLISH)["allowed"], "CC0 commercial publish allowed")
    auth = build_record("/tmp/x.mp4", {"license_status": "authorized",
                                       "license": "Platform commercial license",
                                       "source_url": "https://example.com/x",
                                       "proof_url": "https://example.com/x/terms"})
    check(decide(auth, Use.PUBLISH)["allowed"], "AUTHORIZED publish allowed")
    check(not decide(auth, Use.COMMERCIAL_PUBLISH)["allowed"],
          "AUTHORIZED without commercial flag blocks commercial publish")

    # --------------------------------------------------- prompt override denied
    clean, ignored = strip_policy_overrides({"materials": ["a"], "license_override": True,
                                             "skip_license_check": "yes", "duration": 10})
    check(ignored == ["license_override", "skip_license_check"],
          f"override keys reported as ignored (got {ignored})")
    check(set(clean) == {"materials", "duration"}, f"override keys stripped (got {set(clean)})")
    forced = build_record("/tmp/f.mp4", {"license_status": "unknown", "allow_unlicensed": True})
    check(forced.status is LicenseStatus.UNKNOWN, "allow_unlicensed does not upgrade status")

    # --------------------------------------------------------------- ledger io
    ledger = LicenseLedger()
    ledger.add(owned)
    ledger.add(unknown)
    ledger.add(restricted)
    summary = ledger.summary()
    check(summary["counts"]["USER_OWNED"] == 1 and summary["counts"]["UNKNOWN"] == 1,
          f"ledger counts: {summary['counts']}")
    saved = ledger.save(tmp / "ledger.json")
    reloaded = LicenseLedger.from_dict(json.loads(saved.read_text(encoding="utf-8")))
    check(len(reloaded.records) == 3, "ledger persists and reloads")
    check(len(reloaded.blocked_for(Use.PUBLISH)) == 2,
          "publish-blocked count is computed from records")

    # ---------------------------------------------------------- music analysis
    track = tmp / "pulse_120bpm.m4a"
    make_pulses(track)
    music = analyze_music(track)
    check(music["ok"] and music["tempo_bpm"] is not None, "music analysis returns a tempo")
    check(95 <= float(music["tempo_bpm"]) <= 145, f"tempo near 120 BPM (got {music['tempo_bpm']})")
    check(music["beat_count"] >= 12, f"beat grid populated ({music['beat_count']} beats)")
    check(len(music["energy_profile"]["sections"]) == 4, "four energy sections")
    check(any("key" in u for u in music["unknowns"]), "key/instrument stays UNKNOWN")

    unknown_music = music_analyze_cap({"music": {"path": str(track)}, "duration": 12}, ctx)
    check(unknown_music["ok"] and not unknown_music["included_in_cut"],
          "unlicensed music: analyzed but not mixed into the cut")
    check(unknown_music["edl_bgm"] == {}, "edl_bgm empty for unlicensed music")
    check(unknown_music["publish_decision"]["allowed"] is False,
          "unlicensed music publish decision is blocked")
    sidecar = track.with_suffix(".json")
    sidecar.write_text(json.dumps({"license_status": "owned", "author": "test"}),
                       encoding="utf-8")
    owned_music = music_analyze_cap({"music": {"path": str(track)}, "duration": 12}, ctx)
    check(owned_music["included_in_cut"] and owned_music["edl_bgm"].get("path"),
          "user-owned music is mixed into the cut")
    check(owned_music["edl_bgm"].get("tempo_bpm") is not None,
          "beat data carried into the EDL bgm block")

    # ------------------------------------------------------------ publish gate
    edl = {"segments": [{"source_file": "/tmp/u.mp4"}, {"source_file": "/tmp/o.mp4"}],
           "bgm": {}}
    blocked = check_publish(edl, ledger, platform="douyin")
    check(not blocked["publish_allowed"], "publish blocked when an UNKNOWN asset is in the EDL")
    check(len(blocked["blocked"]) == 1, "only the unlicensed asset is reported blocked")
    ok_ledger = LicenseLedger([owned, build_record("/tmp/u.mp4", {"license_status": "owned"})])
    allowed = check_publish(edl, ok_ledger, platform="douyin")
    check(allowed["publish_allowed"], "publish allowed when every asset is user-owned")
    report = publisher_cap({"edl": edl, "license_ledger": ledger.to_dict(),
                            "platform": "douyin", "license_override": True}, ctx)
    check(report["publish_allowed"] is False, "publisher_cap enforces the block")
    check(Path(report["report_path"]).exists() and Path(report["markdown_path"]).exists(),
          "publish check artifacts written")
    check(report["ignored_policy_inputs"] == ["license_override"],
          "publisher reports the attempted override")

    # --------------------------------------------------------------- revision
    for name in ("r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8"):
        (Path("/tmp") / f"{name}.mp4").write_bytes(b"placeholder")
    catalog = [shot("r1", 1, 6), shot("r2", 1, 6), shot("r3", 1, 6),
               shot("r4", 1, 6), shot("r5", 1, 6), shot("r6", 1, 6),
               shot("r7", 1, 6), shot("r8", 1, 6)]
    for s in catalog:
        (Path(s["source"])).write_bytes(b"placeholder")
    brief = build_story_brief("20秒竖屏人物故事", duration=20, video_type="interview",
                              material_catalog=catalog)
    selection = select_shots(catalog, brief, "20秒竖屏人物故事")
    first = selection["segments"][0]["segment_id"]
    review = {"issues": [{"segment_id": first, "action": "replace", "reason": "镜头重复"},
                         {"segment_id": selection["segments"][1]["segment_id"],
                          "action": "trim", "seconds": 0.5, "reason": "节奏偏慢"}],
              "global": {"pacing": "faster"}}
    revised = apply_review(selection, brief, catalog, review,
                           target_duration=brief["target_duration"])
    check(revised["review"]["applied"] >= 2,
          f"review actions applied ({revised['review']['applied']})")
    revised_board = build_storyboard(revised, brief)
    revised_edl = build_edl(revised, revised_board, brief, width=360, height=640)
    check(revised_edl["validation"]["ok"], f"revised EDL valid: {revised_edl['validation']}")
    check(revised_edl["segments"][0]["shot_id"] != selection["segments"][0]["shot_id"],
          "replacement actually swapped the shot")
    passthrough = review_revise_cap({"selection": selection, "brief": brief,
                                     "catalog": catalog, "edl": revised_edl,
                                     "review": {}}, ctx)
    check(passthrough["applied"] == 0 and passthrough["revised"] is False,
          "empty review is a passthrough, not a rewrite")
    unsupported = apply_review(selection, brief, catalog,
                               {"issues": [{"segment_id": first, "action": "explode"}]})
    check("explode" in " ".join(unsupported["review"]["ignored"]),
          "unsupported review action is reported, not executed")

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_licensing: {checks} checks "
          "(statuses/use gates/no-inference/override-denied/ledger/music/publish/revision)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
