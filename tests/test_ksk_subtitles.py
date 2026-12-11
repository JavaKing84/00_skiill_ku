#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Subtitle burn-in check.

Previously BLOCKED because the bundled imageio ffmpeg had no ``drawtext``.
Now the system ffmpeg 6.1.1 is installed with drawtext and Noto CJK fonts, so
this runs the real render script and verifies the output.  If the host lacks
drawtext the suite returns 3 (BLOCKED_SYSTEM), never a fake PASS.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.config import resolve_ffmpeg, resolve_ffprobe, tool_env  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


def main() -> int:
    ffmpeg = resolve_ffmpeg()
    filters = subprocess.run([ffmpeg, "-hide_banner", "-filters"],
                             capture_output=True, text=True).stdout
    if "drawtext" not in filters:
        print(f"BLOCKED_SYSTEM: {ffmpeg} has no drawtext filter")
        return 3
    font = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
    if not font.exists():
        print("BLOCKED_SYSTEM: no CJK font available")
        return 3

    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "src.mp4"
        out = Path(td) / "out.mp4"
        subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi",
                        "-i", "color=c=0x203040:s=640x360:d=1.2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
                       check=True)
        env = {**tool_env(), "KSK_FFMPEG": ffmpeg, "KSK_FFPROBE": resolve_ffprobe(),
               "KSK_SUBTITLE_FONT": str(font)}
        proc = subprocess.run(
            [sys.executable, str(ROOT / "03_video" / "scripts" / "render.py"),
             "--inputs", str(src), "--out", str(out), "--aspect", "9:16",
             "--subtitle", "你好 00_skill_ku 字幕测试", "--fps", "24"],
            capture_output=True, text=True, timeout=300, env=env)
        check(proc.returncode == 0, f"render.py burns a CJK subtitle (exit {proc.returncode})")
        check(out.exists() and out.stat().st_size > 10_000,
              f"subtitle output exists ({out.stat().st_size if out.exists() else 0} bytes)")
        duration = subprocess.run([resolve_ffprobe(), "-v", "error", "-show_entries",
                                   "format=duration", "-of", "csv=p=0", str(out)],
                                  capture_output=True, text=True).stdout.strip()
        check(abs(float(duration or 0) - 1.2) < 0.5, f"output duration {duration}s")
        if proc.returncode != 0:
            print(proc.stderr[-800:])

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_subtitles: {checks} checks (drawtext + CJK font + real render)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
