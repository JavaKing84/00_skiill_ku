#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate royalty-free synthetic video fixtures for the end-to-end test.

All clips are generated locally with FFmpeg lavfi; they contain no third-party
footage.  Sidecar JSON declares them as owned test assets and provides labels
used to evaluate selection decisions (the analyzer itself never reads them as
"vision" evidence; they are user-provided metadata).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / ".ksk" / "bin"
sys.path.insert(0, str(ROOT))
try:  # cross-platform: system ffmpeg, local link, or imageio-ffmpeg
    from ksk_platform.config import resolve_ffmpeg
    FFMPEG = resolve_ffmpeg()
except Exception:
    FFMPEG = BIN / "ffmpeg" if (BIN / "ffmpeg").exists() else "ffmpeg"
FONT = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc"

CLIPS = {
    "promo": [
        ("promo_hook_energy", 4, "0xF25C05", "HOOK", 880, True, "fast", "bright",
         ["technology", "product", "energy", "hook", "fast"], "A fast energy opener for a tech product"),
        ("promo_problem_dark", 5, "0x1E2A44", "SLOW?", 220, False, "slow", "dark",
         ["problem", "pain", "slow", "dark", "technology"], "A dark, slow scene representing the pain point"),
        ("promo_reveal_cyan", 5, "0x19C3E6", "REVEAL", 440, True, "medium", "bright",
         ["product", "reveal", "technology", "cyan", "clean"], "The product reveal on a clean cyan background"),
        ("promo_value_detail", 5, "0x18A558", "VALUE", 660, True, "slow", "normal",
         ["product", "detail", "value", "closeup", "quality"], "A detail shot showing product value"),
        ("promo_scenario_city", 5, "0x3D6B9E", "CITY", 330, True, "medium", "normal",
         ["scenario", "city", "use", "people", "life"], "A city scenario where the product is used"),
        ("promo_proof_data", 4, "0x7B4BD6", "PROOF", 550, True, "slow", "normal",
         ["proof", "data", "trust", "chart", "evidence"], "A data chart proving the product claim"),
        ("promo_cta_brand", 3, "0xE63B7A", "BUY NOW", 770, True, "static", "bright",
         ["cta", "brand", "buy", "closing", "product"], "The final call to action and brand"),
        ("promo_value_speed", 4, "0x2AA6B5", "FAST", 620, True, "fast", "bright",
         ["value", "speed", "fast", "efficient", "product"], "A value shot about speed and efficiency"),
        ("promo_brand_team", 4, "0xF2A65A", "TEAM", 390, True, "slow", "normal",
         ["brand", "team", "trust", "closing", "people"], "A trusted brand and team closing image"),
    ],
    "interview": [
        ("interview_intro_person", 5, "0x8C5A3C", "MEET LI", 300, True, "slow", "low_key",
         ["person", "intro", "portrait", "interview", "warm"], "A portrait introducing the main person"),
        ("interview_background_room", 5, "0x6E7F80", "HOME", 260, True, "static", "normal",
         ["background", "home", "room", "context", "interview"], "The person's home and background"),
        ("interview_conflict_tension", 5, "0x7A2A2A", "THE LAYOFF", 180, True, "medium", "dark",
         ["conflict", "tension", "layoff", "dark", "interview"], "A tense moment describing a layoff"),
        ("interview_action_work", 5, "0x2E5E4E", "REBUILD", 420, True, "fast", "normal",
         ["action", "work", "rebuild", "hands", "determination"], "The person working to rebuild"),
        ("interview_turn_light", 4, "0xD8C27A", "A NEW START", 520, True, "slow", "bright",
         ["turn", "hope", "light", "change", "interview"], "A bright turning point"),
        ("interview_result_calm", 4, "0x4F6D7A", "TODAY", 340, True, "static", "normal",
         ["result", "calm", "today", "stable", "interview"], "The calm result of the story"),
        ("interview_resolution_sunset", 3, "0xC97B4A", "KEEP GOING", 240, True, "slow", "warm",
         ["resolution", "sunset", "reflection", "theme", "interview"], "A reflective closing image"),
        ("interview_extra_context", 4, "0x5C6E58", "LIFE", 290, True, "slow", "normal",
         ["context", "background", "life", "interview", "person"], "Extra context from the person's life"),
        ("interview_extra_detail", 4, "0x9E6B4F", "HANDS", 360, True, "medium", "low_key",
         ["detail", "hands", "closeup", "work", "interview"], "A detail shot of hands at work"),
    ],
    "narrative": [
        ("story_establish_morning", 5, "0x7FA8C9", "MORNING", 280, True, "slow", "normal",
         ["establish", "morning", "calm", "world", "story"], "A calm morning establishing the world"),
        ("story_theme_city", 5, "0x496A8A", "THE CITY", 320, True, "medium", "normal",
         ["theme", "city", "people", "story", "life"], "The city and its people establish the theme"),
        ("story_conflict_storm", 5, "0x33394A", "STORM", 140, True, "fast", "dark",
         ["conflict", "storm", "danger", "dark", "fast"], "A dark storm introduces the conflict"),
        ("story_build_chase", 5, "0x8A3B2E", "RUN", 480, True, "fast", "low_key",
         ["build", "chase", "run", "action", "tension"], "A chase builds the tension"),
        ("story_climax_burst", 4, "0xE0A21A", "CLIMAX", 780, True, "fast", "bright",
         ["climax", "burst", "bright", "peak", "story"], "The visual and emotional climax"),
        ("story_resolution_night", 6, "0x26304F", "AFTER", 180, True, "static", "dark",
         ["resolution", "night", "quiet", "reflection", "story"], "A quiet night resolves the story"),
        ("story_extra_journey", 4, "0x6A5A8A", "JOURNEY", 410, True, "medium", "normal",
         ["journey", "build", "story", "travel", "people"], "An extra journey beat"),
        ("story_extra_quiet", 4, "0x3C4A5A", "STILL", 210, True, "static", "low_key",
         ["quiet", "reflection", "resolution", "story", "calm"], "An extra quiet reflection"),
    ],
}


def run(cmd: list[str]) -> None:
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"fixture generation failed: {p.stderr[-800:]}")


def make_clip(out: Path, seconds: int, color: str, text: str, freq: int,
              has_audio: bool, motion: str, light: str) -> None:
    # This FFmpeg build has no drawtext; use geometric shapes instead of text.
    grade = {"fast": "hue=h='t*90':s=1.3", "medium": "hue=h='t*25'",
             "slow": "hue=h='t*8'", "static": "hue=h='t*4'"}.get(motion, "hue=h='t*4'")
    if motion in ("fast", "medium"):
        box_x = "60+mod(t*180\\,420)"
    elif motion == "slow":
        box_x = "140+mod(t*24\\,220)"
    else:
        box_x = "150+mod(t*14\\,140)"
    draw = (f"drawbox=x={box_x}:y=70:w=280:h=220:color=white@0.28:t=fill,"
            f"drawbox=x=30:y=300:w=580:h=8:color=black@0.5:t=fill,"
            f"{grade},eq=brightness={'0.08' if light == 'bright' else '-0.05' if light in ('dark', 'low_key') else '0'}:contrast=1.15,"
            f"noise=alls=22:allf=t")
    common = [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error",
              "-f", "lavfi", "-i", f"color=c={color}:s=640x360:r=30:d={seconds}"]
    if has_audio:
        common += ["-f", "lavfi", "-i",
                   f"sine=frequency={freq}:duration={seconds}:sample_rate=48000"]
        fc = f"[0:v]{draw}[v];[1:a]volume=0.55[a]"
        maps = ["-map", "[v]", "-map", "[a]", "-c:a", "aac", "-b:a", "96k"]
    else:
        fc = f"[0:v]{draw}[v]"
        maps = ["-map", "[v]", "-an"]
    run(common + ["-filter_complex", fc] + maps +
        ["-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)])


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / ".ksk" / "test_media"
    manifest = {"schema": "synthetic-test-media-v1", "license_status": "owned", "sets": {}}
    for group, clips in CLIPS.items():
        d = root / group
        d.mkdir(parents=True, exist_ok=True)
        entries = []
        for name, sec, color, text, freq, audio, motion, light, tags, desc in clips:
            out = d / f"{name}.mp4"
            if not out.exists():
                make_clip(out, sec, color, text, freq, audio, motion, light)
            side = out.with_suffix(".json")
            side.write_text(json.dumps({
                "license_status": "owned",
                "description": desc,
                "tags": tags,
                "subject": name.split("_")[1],
                "motion_hint": motion,
                "light_hint": light,
                "synthetic": True,
                "generator": "tests/make_video_fixtures.py",
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            entries.append({"file": str(out), "seconds": sec, "tags": tags})
        manifest["sets"][group] = entries
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    print(f"fixtures -> {root} ({sum(len(v) for v in manifest['sets'].values())} clips)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
