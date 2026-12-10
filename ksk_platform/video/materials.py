"""Material understanding for the video director.

Facts are measured locally (ffprobe/ffmpeg/PIL/optional OpenCV).  Anything that
cannot be measured is explicitly ``UNKNOWN`` with a reason and confidence,
never guessed.  Analyzed frames are cached by file fingerprint.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..config import CACHE_DIR, resolve_ffmpeg, resolve_ffprobe, tool_env
from ..licensing import build_record, metadata_from_sidecar

ANALYSIS_VERSION = "material-profile-v2"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _run(cmd: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          env=tool_env(), errors="replace")


def ffprobe_json(path: str | Path) -> dict:
    p = _run([resolve_ffprobe(), "-v", "error", "-print_format", "json",
              "-show_format", "-show_streams", str(path)], timeout=60)
    if p.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {p.stderr[-400:]}")
    return json.loads(p.stdout or "{}")


def media_info(path: str | Path) -> dict:
    data = ffprobe_json(path)
    fmt = data.get("format") or {}
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    fps = 0.0
    if video:
        rate = str(video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/1")
        try:
            num, den = rate.split("/")
            fps = float(num) / float(den) if float(den) else 0.0
        except Exception:
            fps = 0.0
    return {
        "path": str(Path(path).resolve()),
        "duration": round(float(fmt.get("duration") or 0.0), 3),
        "size_bytes": int(fmt.get("size") or 0),
        "bitrate": int(fmt.get("bit_rate") or 0),
        "container": fmt.get("format_name"),
        "width": int(video.get("width") or 0) if video else 0,
        "height": int(video.get("height") or 0) if video else 0,
        "fps": round(fps, 3),
        "video_codec": video.get("codec_name") if video else None,
        "audio_codec": audio.get("codec_name") if audio else None,
        "has_audio": audio is not None,
        "audio_channels": int(audio.get("channels") or 0) if audio else 0,
        "audio_sample_rate": int(audio.get("sample_rate") or 0) if audio else 0,
    }


def detect_scene_cuts(path: str | Path, threshold: float = 0.30,
                      min_len: float = 0.4) -> tuple[list[float], str]:
    """Return cut timestamps. Prefer PySceneDetect, fall back to ffmpeg scene score."""
    try:
        from scenedetect import ContentDetector, SceneManager, open_video  # type: ignore
        vs = open_video(str(path))
        sm = SceneManager()
        sm.add_detector(ContentDetector(threshold=threshold * 100 if threshold <= 1 else threshold,
                                        min_scene_len=max(1, int(min_len * vs.frame_rate))))
        sm.detect_scenes(video=vs, show_progress=False)
        scenes = sm.get_scene_list(start_in_scene=True)
        cuts = [round(sc[1].get_seconds(), 3) for sc in scenes[:-1]]
        return cuts, "scenedetect:ContentDetector"
    except Exception:
        pass
    p = _run([resolve_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
              "-filter:v", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
             timeout=300)
    cuts = []
    for line in (p.stderr or "").splitlines():
        if "pts_time:" in line:
            m = re.search(r"pts_time:([\d.]+)", line)
            if m:
                t = float(m.group(1))
                if not cuts or t - cuts[-1] >= min_len:
                    cuts.append(round(t, 3))
    return cuts, "ffmpeg:scene-select"


def extract_frame(path: str | Path, t: float, out: Path, width: int = 480) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    p = _run([resolve_ffmpeg(), "-y", "-v", "error", "-ss", f"{max(0.0, t):.3f}",
              "-i", str(path), "-frames:v", "1", "-vf", f"scale={width}:-2",
              "-q:v", "3", str(out)], timeout=60)
    if p.returncode != 0 or not out.exists():
        raise RuntimeError(f"frame extraction failed at {t}s: {p.stderr[-300:]}")
    return out


def _pil_metrics(img: Any) -> dict:
    import numpy as np
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    gray = arr.mean(axis=2)
    hsv = np.asarray(img.convert("HSV"), dtype=np.float32)
    lap = np.abs(np.diff(gray, axis=0)).mean() + np.abs(np.diff(gray, axis=1)).mean()
    return {
        "brightness": float(gray.mean() / 255.0),
        "contrast": float(gray.std() / 128.0),
        "saturation": float(hsv[:, :, 1].mean() / 255.0),
        "sharpness": float(lap / 255.0),
        "rgb_mean": [round(float(arr[:, :, i].mean() / 255.0), 4) for i in range(3)],
    }


def _dhash(img: Any, size: int = 8) -> str:
    import numpy as np
    small = img.convert("L").resize((size + 1, size))
    arr = np.asarray(small, dtype=np.int16)
    bits = (arr[:, 1:] > arr[:, :-1]).flatten()
    return "".join("1" if b else "0" for b in bits)


def _histogram(img: Any) -> list[float]:
    h = img.convert("RGB").resize((64, 64)).histogram()
    total = float(sum(h)) or 1.0
    return [round(v / total, 5) for v in h]


def _face_ratio(img: Any) -> tuple[float | None, str]:
    try:
        import cv2
        import numpy as np
    except Exception:
        return None, "opencv unavailable; face/scale left UNKNOWN"
    try:
        arr = np.asarray(img.convert("RGB"))
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        if cascade.empty():
            return None, "haar cascade unavailable"
        faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5,
                                         minSize=(max(24, arr.shape[1] // 20),) * 2)
        if len(faces) == 0:
            return 0.0, "opencv haar: no frontal face"
        h, w = gray.shape[:2]
        ratio = max((fw * fh for (_, _, fw, fh) in faces), default=0) / float(w * h)
        return round(float(ratio), 4), f"opencv haar: {len(faces)} face(s)"
    except Exception as exc:
        return None, f"face detection failed: {exc}"


def _label_brightness(v: float) -> str:
    if v < 0.18:
        return "dark"
    if v < 0.45:
        return "low_key"
    if v < 0.75:
        return "normal"
    return "bright"


def _label_temperature(rgb: list[float]) -> str:
    r, g, b = rgb
    if r - b > 0.06:
        return "warm"
    if b - r > 0.06:
        return "cool"
    return "neutral"


def analyze_shot(path: str | Path, start: float, end: float, workdir: Path,
                 shot_id: str, sample_fps: float = 1.0) -> dict:
    dur = max(0.0, end - start)
    if dur < 0.05:
        return {
            "shot_id": shot_id, "source": str(Path(path).resolve()), "start": round(start, 3),
            "end": round(end, 3), "duration": round(dur, 3), "shot_scale": "UNKNOWN",
            "scale_confidence": 0.0, "facts": {}, "unknowns": ["shot too short to sample"],
            "evidence": [], "quality": 0.0,
        }
    # representative frames: head/center/tail + extra for long shots
    offsets = {0.15, 0.5, max(0.0, dur - 0.15)}
    if dur >= 6:
        offsets |= {dur * 0.25, dur * 0.75}
    if dur >= 15:
        offsets |= {dur * 0.125, dur * 0.375, dur * 0.625, dur * 0.875}
    stamps = sorted({round(min(max(0.0, o), max(0.0, dur - 0.05)), 3) for o in offsets})
    max_samples = max(3, int(dur * sample_fps))
    if len(stamps) > max_samples:
        step = len(stamps) / max_samples
        stamps = [stamps[int(i * step)] for i in range(max_samples)]

    from PIL import Image
    import numpy as np

    metrics, frame_paths, hashes, hists, faces, face_reasons = [], [], [], [], [], []
    prev_gray = None
    diffs = []
    for idx, off in enumerate(stamps):
        fp = extract_frame(path, start + off, workdir / f"{shot_id}_f{idx:02d}.jpg")
        img = Image.open(fp).convert("RGB")
        m = _pil_metrics(img)
        metrics.append(m)
        frame_paths.append(str(fp))
        hashes.append(_dhash(img))
        hists.append(_histogram(img))
        fr, reason = _face_ratio(img)
        faces.append(fr)
        face_reasons.append(reason)
        gray = np.asarray(img.convert("L").resize((160, 90)), dtype=np.float32)
        if prev_gray is not None:
            diffs.append(float(np.mean(np.abs(gray - prev_gray)) / 255.0))
        prev_gray = gray

    motion = float(sum(diffs) / len(diffs)) if diffs else 0.0
    motion_label = ("static" if motion < 0.008 else "slow" if motion < 0.03
                    else "medium" if motion < 0.09 else "fast")
    brightness = float(sum(m["brightness"] for m in metrics) / len(metrics))
    contrast = float(sum(m["contrast"] for m in metrics) / len(metrics))
    saturation = float(sum(m["saturation"] for m in metrics) / len(metrics))
    sharpness = float(sum(m["sharpness"] for m in metrics) / len(metrics))
    rgb = [float(sum(m["rgb_mean"][i] for m in metrics) / len(metrics)) for i in range(3)]

    known_faces = [f for f in faces if f is not None]
    face_ratio = max(known_faces) if known_faces else None
    if face_ratio is None:
        shot_scale, scale_conf, scale_method = "UNKNOWN", 0.0, "face detector unavailable"
    elif face_ratio >= 0.18:
        shot_scale, scale_conf, scale_method = "特写", 0.55, "frontal-face area heuristic"
    elif face_ratio >= 0.08:
        shot_scale, scale_conf, scale_method = "近景", 0.50, "frontal-face area heuristic"
    elif face_ratio >= 0.03:
        shot_scale, scale_conf, scale_method = "中景", 0.45, "frontal-face area heuristic"
    elif face_ratio > 0:
        shot_scale, scale_conf, scale_method = "远景", 0.40, "frontal-face area heuristic"
    else:
        shot_scale, scale_conf, scale_method = "UNKNOWN", 0.0, "no frontal face; cannot infer shot size from face ratio"

    quality = max(0.0, min(1.0, 0.45 * min(1.0, sharpness / 0.08)
                            + 0.25 * min(1.0, contrast * 2)
                            + 0.15 * (1.0 - min(1.0, max(0.0, saturation - 0.7) * 2))
                            + 0.15 * (1.0 - min(1.0, motion))))
    unknowns = [
        "camera_motion: single frames cannot distinguish pan/tilt/dolly without tracking ground truth",
        "subject_position/composition: no subject detector configured",
        "emotion: local pixels do not determine emotional meaning",
        "scene_description: no vision model configured",
    ]
    if face_ratio is None:
        unknowns.append("shot_scale: face detector unavailable")
    return {
        "shot_id": shot_id,
        "source": str(Path(path).resolve()),
        "start": round(start, 3),
        "end": round(end, 3),
        "duration": round(dur, 3),
        "shot_scale": shot_scale,
        "scale_confidence": scale_conf,
        "scale_method": scale_method,
        "face_area_ratio": face_ratio,
        "face_count": len([f for f in known_faces if f > 0]) if known_faces else None,
        "motion_score": round(motion, 5),
        "motion_label": motion_label,
        "brightness": round(brightness, 4),
        "lighting": _label_brightness(brightness),
        "contrast": round(contrast, 4),
        "saturation": round(saturation, 4),
        "color_temperature": _label_temperature(rgb),
        "sharpness": round(sharpness, 5),
        "quality_score": round(quality, 3),
        "tags": [],  # semantic tags are added only from user/vision evidence
        "facts": {
            "duration": round(dur, 3),
            "motion_label": motion_label,
            "lighting": _label_brightness(brightness),
            "color_temperature": _label_temperature(rgb),
            "frame_count": len(metrics),
        },
        "unknowns": unknowns,
        "evidence": {
            "frames": frame_paths,
            "frame_metrics": metrics,
            "hashes": hashes,
            "histograms": hists,
            "face_detection": face_reasons,
            "methods": ["ffmpeg frame sampling", "PIL/numpy stats", "dHash", "optional OpenCV Haar face"],
        },
    }


def analyze_audio(path: str | Path) -> dict:
    info = media_info(path)
    if not info["has_audio"]:
        return {"has_audio": False, "speech": "UNKNOWN", "music": "UNKNOWN",
                "ambient": "UNKNOWN", "quality": "UNKNOWN",
                "unknowns": ["no audio stream"]}
    p = _run([resolve_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
              "-af", "volumedetect", "-f", "null", "-"], timeout=180)
    mean_db = max_db = None
    for line in (p.stderr or "").splitlines():
        m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", line)
        if m:
            mean_db = float(m.group(1))
        m = re.search(r"max_volume:\s*(-?[\d.]+) dB", line)
        if m:
            max_db = float(m.group(1))
    sp = _run([resolve_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
               "-af", "silencedetect=noise=-45dB:d=0.8", "-f", "null", "-"], timeout=180)
    silences = []
    cur = None
    for line in (sp.stderr or "").splitlines():
        m = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        if m:
            cur = float(m.group(1))
        m = re.search(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", line)
        if m and cur is not None:
            silences.append({"start": round(max(0.0, cur), 2),
                             "end": round(float(m.group(1)), 2),
                             "duration": round(float(m.group(2)), 2)})
            cur = None
    quality = "UNKNOWN"
    if max_db is not None:
        if max_db < -45:
            quality = "silent"
        elif max_db > -0.5:
            quality = "clipping_risk"
        elif mean_db is not None and mean_db < -35:
            quality = "quiet"
        else:
            quality = "ok"
    return {
        "has_audio": True,
        "mean_volume_db": mean_db,
        "max_volume_db": max_db,
        "silence_spans": silences,
        "quality": quality,
        "speech": "UNKNOWN",
        "music": "UNKNOWN",
        "ambient": "UNKNOWN",
        "unknowns": ["speech/music/ambient labels require ASR or a source metadata sidecar"],
    }


def file_fingerprint(path: Path) -> str:
    stat = path.stat()
    h = hashlib.sha256()
    h.update(f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{ANALYSIS_VERSION}".encode())
    return h.hexdigest()[:20]


def analyze_material(path: str | Path, workdir: Path, use_cache: bool = True) -> dict:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"material not found: {path}")
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / "materials" / f"{file_fingerprint(path)}.json"
    if use_cache and cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("source") == str(path.resolve()):
                # rights metadata may have been corrected since the cache was written
                cached["license"] = build_record(
                    path, cached.get("provided_metadata") or {}, kind="video").to_dict()
                cached["cache_hit"] = True
                return cached
        except Exception:
            pass
    info = media_info(path)
    cuts, method = detect_scene_cuts(path)
    duration = info["duration"] or 0.0
    bounds = [0.0] + [c for c in cuts if 0.05 < c < duration - 0.05] + [duration]
    bounds = sorted(set(bounds))
    merged: list[tuple[float, float]] = []
    for i in range(len(bounds) - 1):
        a, b = bounds[i], bounds[i + 1]
        if b - a < 0.10:
            continue
        if b - a < 0.40 and merged:
            # merge encoder tail fragments into the previous shot
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    fingerprint = file_fingerprint(path)
    frame_root = CACHE_DIR / "materials" / "frames" / fingerprint
    shots = []
    for a, b in merged:
        shots.append(analyze_shot(path, a, b, frame_root, f"S{len(shots) + 1:02d}"))
    tags = [t for t in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", path.stem) if t]
    provided = metadata_from_sidecar(path)
    license_record = build_record(path, provided, kind="video").to_dict()
    for shot in shots:
        shot["tags"] = list(dict.fromkeys(tags + (provided.get("tags") or [])))
        shot["provided_metadata"] = {k: v for k, v in provided.items() if k != "tags"}
    profile = {
        "schema": ANALYSIS_VERSION,
        "source": str(path.resolve()),
        "cache_hit": False,
        "media": info,
        "scene_detection": method,
        "cuts": cuts,
        "shot_count": len(shots),
        "shots": shots,
        "audio": analyze_audio(path),
        "tags": tags,
        "provided_metadata": provided,
        "license": license_record,
        "unknowns": sorted({u.split(":")[0] for s in shots for u in s["unknowns"]}),
        "analysis_methods": ["ffprobe", method, "ffmpeg frame sampling", "PIL/numpy statistics",
                             "dHash", "optional OpenCV Haar"],
        "created_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
    }
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
    return profile


def analyze_materials(paths: list[str | Path], workdir: Path, parallel: int = 2) -> dict:
    workdir = Path(workdir)
    results, errors = [], []
    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        futs = {pool.submit(analyze_material, p, workdir): str(p) for p in paths}
        for fut, p in futs.items():
            try:
                results.append(fut.result())
            except Exception as exc:
                errors.append({"source": p, "error": str(exc)})
    results.sort(key=lambda r: r["source"])
    return {
        "schema": "material-set-v2",
        "materials": results,
        "errors": errors,
        "total_shots": sum(m["shot_count"] for m in results),
        "total_duration": round(sum(m["media"]["duration"] for m in results), 2),
        # A failed file must not invalidate the whole set: the caller decides
        # per asset and continues with what was analyzed.
        "ok": bool(results),
    }


def public_shot_catalog(profiles: list[dict]) -> list[dict]:
    """Flatten shots for selection (keeps evidence paths but drops bulky frame metrics)."""
    out = []
    for prof in profiles:
        license_info = prof.get("license") or {}
        for s in prof.get("shots", []):
            out.append({
                "shot_id": f"{Path(prof['source']).stem}:{s['shot_id']}",
                "source": prof["source"],
                "start": s["start"],
                "end": s["end"],
                "duration": s["duration"],
                "shot_scale": s["shot_scale"],
                "scale_confidence": s["scale_confidence"],
                "motion_score": s["motion_score"],
                "motion_label": s["motion_label"],
                "brightness": s["brightness"],
                "lighting": s["lighting"],
                "color_temperature": s["color_temperature"],
                "quality_score": s["quality_score"],
                "face_area_ratio": s["face_area_ratio"],
                "tags": s.get("tags", []),
                "unknowns": s.get("unknowns", []),
                "evidence": {"frames": s.get("evidence", {}).get("frames", [])[:3]},
                "media": {"width": prof["media"]["width"], "height": prof["media"]["height"],
                          "has_audio": prof["media"]["has_audio"]},
                "license": {
                    "status": license_info.get("status", "UNKNOWN"),
                    "license_type": license_info.get("license_type", ""),
                    "source_url": license_info.get("source_url", ""),
                    "proof_url": license_info.get("proof_url", ""),
                    "commercial_use": license_info.get("commercial_use"),
                    "modify_allowed": license_info.get("modify_allowed"),
                    "redistribute_allowed": license_info.get("redistribute_allowed"),
                },
            })
    return out
