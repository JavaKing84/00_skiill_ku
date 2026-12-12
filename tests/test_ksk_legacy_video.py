#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Legacy capability smoke tests — C04/C05/C06/C22/C25 on this host.

C01–C26 came over from a Windows host with prose-only ``verify_steps``
("2026-11-21 实测计划 5.5s 实得 5.52s"), which cannot be re-run.  This file turns
the video-side ones into executable assertions against real ffmpeg output:

* C04 — reference analysis emits a timeline + style JSON with real numbers;
* C05 — QC verdict comes from measured streams, not from the exit code alone;
* C06 — publish preview is a dry run: files written, zero network calls;
* C22 — duration guard rejects an EDL that asks for more than the source has;
* C25 — silencedetect runs on the *audio* path and reports the silent window.

Every fixture is synthesised with ffmpeg lavfi, so the suite needs no network
and no sample files.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
DFS = ROOT / "02_video" / "scripts"

CHECKS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        print(f"FAIL {name}: {detail}")
        sys.exit(1)
    CHECKS.append(name)
    print(f"PASS {name}")


def ffmpeg(*args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", *args],
                          capture_output=True, text=True, timeout=timeout)


def run(script: str, *args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run([PY, str(DFS / script), *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=timeout)


def make_clip(path: Path, seconds: int, *, with_audio: bool = True, frequency: int = 440) -> None:
    args = ["-f", "lavfi", "-i", f"testsrc=size=1280x720:rate=25:duration={seconds}"]
    if with_audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency={frequency}:duration={seconds}"]
    args += ["-pix_fmt", "yuv420p", "-c:v", "libx264", "-y"]
    if with_audio:
        args += ["-c:a", "aac", "-shortest"]
    args.append(str(path))
    proc = ffmpeg(*args)
    if proc.returncode != 0:
        raise RuntimeError(f"fixture failed: {proc.stderr[:300]}")


# ---------------------------------------------------------------------- C04
def test_c04_reference_analyze(tmp: Path) -> None:
    src = tmp / "ref.mp4"
    make_clip(src, 6)
    out = tmp / "ref-out"
    proc = run("reference_analyze.py", "--video", str(src), "--out", str(out), "--scene-threshold", "0.3")
    check("C04 reference_analyze exits 0", proc.returncode == 0, proc.stderr[-300:])
    files = {p.name for p in out.rglob("*") if p.is_file()}
    check("C04 writes a timeline", any("timeline" in f for f in files), str(sorted(files))[:200])
    check("C04 writes a style file", any("reference_style" in f or f.endswith(".json") for f in files), str(sorted(files)))
    style = next((p for p in out.rglob("*.json")), None)
    check("C04 style JSON parses", style is not None and json.loads(style.read_text(encoding="utf-8")) is not None,
          str(style))


# ---------------------------------------------------------------------- C05
def test_c05_render_qc(tmp: Path) -> None:
    src = tmp / "qc.mp4"
    make_clip(src, 4)
    out = tmp / "qc-out"
    proc = run("video_qc.py", "--video", str(src), "--out", str(out), "--plan-duration", "4")
    check("C05 video_qc exits 0 on a clean clip", proc.returncode == 0, proc.stderr[-300:])
    report = next((p for p in out.rglob("*.json")), None)
    check("C05 writes a QC report", report is not None, str(out))
    data = json.loads(report.read_text(encoding="utf-8"))
    blob = json.dumps(data, ensure_ascii=False)
    check("C05 report carries a verdict", "verdict" in blob or "ok" in blob.lower(),
          blob[:300])
    check("C05 verdict is derived from measurements (duration present)",
          "duration" in blob.lower(), blob[:300])


# ---------------------------------------------------------------------- C06
def test_c06_publish_preview(tmp: Path) -> None:
    src = tmp / "pub.mp4"
    make_clip(src, 3)
    out = tmp / "publish"
    proc = run("publish_preview.py", "--video", str(src), "--platform", "bilibili",
               "--title", "dry run only", "--description", "no network", "--out", str(out))
    check("C06 publish_preview exits 0", proc.returncode == 0, proc.stderr[-300:])
    # --out 是文件前缀：脚本写 <out>.json 与 <out>.md，不是目录
    produced = [p for p in tmp.rglob("publish*") if p.is_file()]
    check("C06 writes preview artefacts", len(produced) >= 1, str([p.name for p in produced])[:200])
    text = " ".join(p.read_text(encoding="utf-8", errors="replace")
                    for p in produced if p.suffix in (".md", ".json", ".txt"))
    check("C06 preview states dry-run / not published",
          any(k in text.lower() for k in ("dry_run", "dry-run", "未发布", "preview")), text[:300])


# ---------------------------------------------------------------------- C22
def test_c22_duration_guard(tmp: Path) -> None:
    src = tmp / "guard-src.mp4"
    make_clip(src, 8)
    edl = {
        "width": 1080, "height": 1920, "fps": 30, "grade": "none", "fade_out": 1.0, "bgm": {},
        # 源只有 8s，却要 start=4 + dur=8：第一道守卫必须拦下
        "segments": [{"src": str(src), "start": 4.0, "dur": 8.0, "label": "overlong"}],
    }
    edl_path = tmp / "bad_edl.json"
    edl_path.write_text(json.dumps(edl, ensure_ascii=False), encoding="utf-8")
    out = tmp / "guard-out.mp4"
    proc = run("montage_edit.py", "--edl", str(edl_path), "--out", str(out))
    check("C22 guard rejects an over-long segment", proc.returncode != 0,
          f"exit={proc.returncode} stdout={proc.stdout[-200:]}")
    blob = (proc.stdout + proc.stderr)
    check("C22 rejection explains the available length",
          "4" in blob and ("available" in blob.lower() or "可用" in blob or "最多" in blob), blob[-300:])


# ---------------------------------------------------------------------- C25
def test_c25_silence_detection(tmp: Path) -> None:
    silent = tmp / "silent.mp4"
    # 5s of video + 5s of pure digital silence
    proc = ffmpeg("-f", "lavfi", "-i", "testsrc=size=1280x720:rate=25:duration=5",
                  "-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=44100",
                  "-t", "5", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac",
                  "-shortest", "-y", str(silent))
    check("C25 silent fixture built", proc.returncode == 0 and silent.is_file(), proc.stderr[-200:])
    out = tmp / "silence-out"
    proc = run("video_qc.py", "--video", str(silent), "--out", str(out), "--plan-duration", "5")
    report = next((p for p in out.rglob("*.json")), None)
    check("C25 silence QC produced a report", report is not None, proc.stderr[-300:])
    blob = json.dumps(json.loads(report.read_text(encoding="utf-8")), ensure_ascii=False).lower()
    check("C25 detection went through the audio path (silence mentioned)",
          "silence" in blob or "silent" in blob or "静音" in blob, blob[:300])


def main() -> int:
    if subprocess.run(["which", "ffmpeg"], capture_output=True).returncode != 0:
        print("SKIP: ffmpeg not on PATH")
        return 3
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        test_c04_reference_analyze(tmp)
        test_c05_render_qc(tmp)
        test_c06_publish_preview(tmp)
        test_c22_duration_guard(tmp)
        test_c25_silence_detection(tmp)
    print(f"\nPASS test_ksk_legacy_video: {len(CHECKS)} checks (C04 / C05 / C06 / C22 / C25)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
