"""Render adapters.

Rough cut and final render both go through the existing, already-tested
``02_video/scripts/montage_edit.py``.  The platform does not re-implement
FFmpeg concatenation; it produces the EDL contract and verifies the result.
"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ..config import VIDEO_SCRIPTS, python_exe, resolve_ffmpeg, tool_env
from .storyboard import montage_view


class RenderError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          env=tool_env(), errors="replace")


def write_montage_edl(edl: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(montage_view(edl), ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def run_montage(edl_path: str | Path, out_path: str | Path, work: str | Path | None = None,
                timeout: int = 1800) -> dict:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [python_exe(), str(VIDEO_SCRIPTS / "montage_edit.py"),
           "--edl", str(edl_path), "--out", str(out)]
    if work:
        Path(work).mkdir(parents=True, exist_ok=True)
        cmd += ["--work", str(work)]
    p = _run(cmd, timeout=timeout)
    report_path = out.with_suffix(".json")
    report = {}
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            report = {}
    if p.returncode != 0:
        raise RenderError(
            f"montage_edit failed rc={p.returncode}: {(p.stderr or p.stdout)[-1200:]}"
        )
    if not out.exists() or out.stat().st_size < 1024:
        raise RenderError(f"render produced no usable file: {out}")
    report.setdefault("output", str(out))
    report["stdout_tail"] = (p.stdout or "")[-4000:]
    return report


def _even(n: int) -> int:
    return n if n % 2 == 0 else n - 1


def rough_edl(edl: dict, width: int | None = None, height: int | None = None,
              fps: int = 24) -> dict:
    rough = copy.deepcopy(edl)
    # Preserve the target aspect ratio; cap the long edge at 360px for speed.
    ew, eh = int(edl.get("width", 1080)), int(edl.get("height", 1920))
    if width is None or height is None:
        if ew >= eh:
            width = width or 360
            height = height or max(180, int(360 * eh / max(1, ew)))
        else:
            height = height or 360
            width = width or max(180, int(360 * ew / max(1, eh)))
    rough["width"] = _even(width)
    rough["height"] = _even(height)
    rough["fps"] = fps
    rough["grade"] = "none"
    rough["bgm"] = {}
    rough["fade_out"] = min(1.0, float(edl.get("fade_out", 1.0)))
    return rough


def render_rough_cut(edl: dict, out_path: str | Path, workdir: str | Path) -> dict:
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    rough = rough_edl(edl)
    edl_path = write_montage_edl(rough, workdir / "rough_edl.json")
    report = run_montage(edl_path, out_path, workdir / "rough_parts")
    contact = make_contact_sheet(Path(out_path), edl, workdir / "contact_sheet.jpg")
    report["contact_sheet"] = str(contact)
    report["rough_edl"] = str(edl_path)
    report["rough_width"] = rough["width"]
    report["rough_height"] = rough["height"]
    return report


def render_final(edl: dict, out_path: str | Path, workdir: str | Path) -> dict:
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    edl_path = write_montage_edl(edl, workdir / "final_edl.json")
    report = run_montage(edl_path, out_path, workdir / "final_parts")
    report["edl_used"] = str(edl_path)
    return report


def _font(size: int = 16):
    for candidate in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/msyh.ttc",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except Exception:
                continue
    return ImageFont.load_default()


def make_contact_sheet(video: Path, edl: dict, out: Path, cols: int = 4,
                       thumb_w: int = 240) -> Path:
    """A human-review contact sheet built from the actual rough cut."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.parent / "contact_frames"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, seg in enumerate(edl.get("segments", [])):
        mid = (float(seg["timeline_in"]) + float(seg["timeline_out"])) / 2
        fp = tmp / f"c{i:03d}.jpg"
        p = _run([resolve_ffmpeg(), "-y", "-v", "error", "-ss", f"{mid:.3f}",
                  "-i", str(video), "-frames:v", "1", "-vf", f"scale={thumb_w}:-2",
                  "-q:v", "3", str(fp)], timeout=60)
        if fp.exists():
            frames.append((fp, seg))
    if not frames:
        raise RenderError("contact sheet: no frames extracted")
    sample = Image.open(frames[0][0])
    tw, th = sample.size
    label_h = 46
    rows = (len(frames) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * (th + label_h)), (20, 20, 20))
    draw = ImageDraw.Draw(sheet)
    font = _font(14)
    for idx, (fp, seg) in enumerate(frames):
        img = Image.open(fp).convert("RGB")
        if img.size != (tw, th):
            img = img.resize((tw, th))
        x = (idx % cols) * tw
        y = (idx // cols) * (th + label_h)
        sheet.paste(img, (x, y))
        label = f"{seg['segment_id']} {seg['story_beat']} {seg['duration']:.1f}s"
        draw.text((x + 4, y + th + 3), label, fill=(230, 230, 230), font=font)
        draw.text((x + 4, y + th + 21),
                  f"{Path(seg['source_file']).name} @{seg['source_in']:.1f}",
                  fill=(160, 160, 160), font=font)
    sheet.save(out, quality=88)
    shutil.rmtree(tmp, ignore_errors=True)
    return out


def technical_qc(video: str | Path, out_dir: str | Path,
                 plan_json: str | Path | None = None,
                 max_freeze: float = 0.0, timeout: int = 900) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [python_exe(), str(VIDEO_SCRIPTS / "video_qc.py"),
           "--video", str(video), "--out", str(out_dir)]
    if plan_json:
        cmd += ["--plan-json", str(plan_json)]
    if max_freeze:
        cmd += ["--max-freeze", str(max_freeze)]
    p = _run(cmd, timeout=timeout)
    qc_path = out_dir / "video_qc.json"
    data = {}
    if qc_path.exists():
        data = json.loads(qc_path.read_text(encoding="utf-8"))
    data["exit_code"] = p.returncode
    data["stderr_tail"] = (p.stderr or "")[-1500:]
    if not data.get("verdict"):
        raise RenderError(f"technical QC produced no report: {p.stderr[-500:]}")
    return data


def probe(path: str | Path) -> dict:
    from .materials import media_info
    return media_info(path)
