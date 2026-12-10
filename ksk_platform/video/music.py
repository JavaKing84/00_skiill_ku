"""Music analysis: tempo, beat grid, energy profile.

Local, offline and honest: it reads the decoded PCM with numpy, estimates a
tempo and a beat grid, and labels sections by measured energy.  It never claims
key/instrument/genre recognition, and it never decides whether a track may be
published — that is :mod:`ksk_platform.licensing`' job.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from ..config import resolve_ffmpeg, tool_env
from .materials import media_info

SR = 22050
WIN = 1024
HOP = 512
MAX_ANALYZE_SECONDS = 180.0


def _decode(path: str | Path, seconds: float) -> np.ndarray:
    proc = subprocess.run(
        [resolve_ffmpeg(), "-v", "error", "-i", str(path), "-vn", "-ac", "1",
         "-ar", str(SR), "-t", f"{seconds:.2f}", "-f", "s16le", "-"],
        capture_output=True, env=tool_env(), timeout=300,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"audio decode failed: {proc.stderr[-300:]!r}")
    samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    return samples


def _envelope(samples: np.ndarray) -> np.ndarray:
    if len(samples) < WIN:
        return np.zeros(1, dtype=np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(samples, WIN)[::HOP]
    return np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12).astype(np.float32)


def _estimate_tempo(onset: np.ndarray, frame_rate: float) -> tuple[float | None, int, float]:
    if len(onset) < 16 or float(onset.max()) <= 1e-6:
        return None, 0, 0.0
    centered = onset - onset.mean()
    autocorr = np.correlate(centered, centered, mode="full")[len(centered) - 1:]
    lag_min = max(2, int(round(frame_rate * 60.0 / 200.0)))
    lag_max = min(len(autocorr) - 2, int(round(frame_rate * 60.0 / 50.0)))
    if lag_max <= lag_min:
        return None, 0, 0.0
    window = autocorr[lag_min:lag_max + 1]
    lag = int(np.argmax(window)) + lag_min
    confidence = float(autocorr[lag] / (autocorr[0] or 1.0))
    bpm = 60.0 * frame_rate / lag
    # octave correction into a musical range
    while bpm < 70:
        bpm *= 2
        lag = max(2, lag // 2)
    while bpm > 180:
        bpm /= 2
        lag = lag * 2
    return round(bpm, 1), lag, round(max(0.0, min(1.0, confidence * 4)), 3)


def _beat_times(onset: np.ndarray, lag: int, seconds: float) -> list[float]:
    if lag <= 1 or len(onset) <= lag:
        return []
    best_offset, best_score = 0, -1.0
    for offset in range(lag):
        score = float(onset[offset::lag].sum())
        if score > best_score:
            best_offset, best_score = offset, score
    times = [round(i * HOP / SR, 3) for i in range(best_offset, len(onset), lag)]
    return [t for t in times if t <= seconds][:600]


def _sections(rms: np.ndarray, seconds: float) -> list[dict]:
    if len(rms) < 4 or seconds <= 0:
        return []
    labels = ("intro", "build", "climax", "outro")
    bounds = np.linspace(0, len(rms), 5)
    out = []
    for i, label in enumerate(labels):
        chunk = rms[int(bounds[i]):int(bounds[i + 1])]
        if len(chunk) == 0:
            continue
        out.append({
            "index": i, "label": label,
            "start": round(seconds * i / 4, 2),
            "end": round(seconds * (i + 1) / 4, 2),
            "mean_rms": round(float(chunk.mean()), 4),
        })
    if out:
        peak = max(s["mean_rms"] for s in out) or 1.0
        for section in out:
            section["relative_energy"] = round(section["mean_rms"] / peak, 3)
    return out


def analyze_music(path: str | Path) -> dict:
    path = Path(path).expanduser().resolve()
    info = media_info(path)
    if not info["has_audio"]:
        return {"schema": "music-analysis-v1", "ok": False, "path": str(path),
                "reason": "no audio stream", "beat_grid": [], "tempo_bpm": None,
                "unknowns": ["no audio stream"]}
    seconds = min(float(info["duration"] or 0.0), MAX_ANALYZE_SECONDS)
    samples = _decode(path, seconds)
    rms = _envelope(samples)
    onset = np.maximum(0.0, np.diff(rms)) if len(rms) > 1 else np.zeros(1, np.float32)
    if float(onset.max() or 0) > 0:
        onset = onset / float(onset.max())
    frame_rate = SR / HOP
    bpm, lag, confidence = _estimate_tempo(onset, frame_rate)
    beats = _beat_times(onset, lag, seconds) if bpm else []
    energy = {
        "mean_rms": round(float(rms.mean()) if len(rms) else 0.0, 4),
        "max_rms": round(float(rms.max()) if len(rms) else 0.0, 4),
        "silence_ratio": round(float((rms < 0.005).mean()) if len(rms) else 1.0, 3),
        "sections": _sections(rms, seconds),
        "curve": [round(float(v), 4) for v in
                  (rms[:: max(1, len(rms) // 60)][:60] if len(rms) else [])],
    }
    return {
        "schema": "music-analysis-v1",
        "ok": True,
        "path": str(path),
        "duration": round(seconds, 3),
        "tempo_bpm": bpm,
        "tempo_confidence": confidence,
        "beat_count": len(beats),
        "beat_grid": beats,
        "energy_profile": energy,
        "method": "ffmpeg PCM decode -> numpy RMS onset -> autocorrelation tempo",
        "unknowns": [
            "key/instrument/genre: not measurable without a model; left UNKNOWN",
            "downbeat/musical bar: estimate only; not asserted",
        ],
    }
