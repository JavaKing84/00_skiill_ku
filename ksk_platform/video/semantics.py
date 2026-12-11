"""Semantic observation layer for video.

This module separates three very different things:

* media facts  — resolution, cuts, brightness, motion (ffmpeg/numpy);
* semantic observations — scene/subject/action/emotion (only from a vision model);
* narrative inference — shot role, story function (director rules).

Without a vision provider every semantic field is ``UNOBSERVED`` with a reason.
Nothing from the media-fact layer is relabelled as understanding.
"""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Protocol

SEMANTIC_FIELDS = ("description", "subjects", "actions", "setting", "emotion")


class VisionProvider(Protocol):
    name: str

    def describe_shot(self, shot: dict, frames: list[str], hint: str) -> dict: ...


class RouterVisionProvider:
    """OpenAI-compatible vision call through the model router."""

    name = "router_vision"

    def __init__(self, router, route: str = "vision.image", max_frames: int = 3):
        self.router = router
        self.route = route
        self.max_frames = max_frames

    def describe_shot(self, shot: dict, frames: list[str], hint: str) -> dict:
        content: list[dict] = [{
            "type": "text",
            "text": ("你是视频剪辑助理。只描述你能从画面确认的内容，不要猜测。"
                     "输出严格 JSON：{\"description\": str, \"subjects\": [str], "
                     "\"actions\": [str], \"setting\": str, \"emotion\": str, "
                     "\"confidence\": 0-1}。\n"
                     f"镜头上下文：时长 {shot.get('duration')}s，"
                     f"景别标签 {shot.get('shot_scale')}，目标：{hint}"),
        }]
        for frame in frames[: self.max_frames]:
            path = Path(frame)
            if not path.is_file():
                continue
            data = base64.b64encode(path.read_bytes()).decode()
            content.append({"type": "image_url", "image_url": {
                "url": f"data:image/jpeg;base64,{data}"}})
        if len(content) == 1:
            raise RuntimeError("no readable frames for vision analysis")
        result = self.router.complete(self.route, [{"role": "user", "content": content}],
                                      use_cache=False)
        text = str(result.get("text") or "").strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise RuntimeError("vision model did not return JSON")
        parsed = json.loads(text[start:end + 1])
        parsed["_model"] = f"{result.get('provider')}/{result.get('model')}"
        return parsed


def _empty_shot(shot_id: str, reason: str) -> dict:
    return {
        "shot_id": shot_id, "status": "UNOBSERVED", "provenance": "none",
        "reason": reason, "model": "", "confidence": None,
        **{field: None for field in SEMANTIC_FIELDS},
    }


def analyze_semantics(profile: dict, *, provider: VisionProvider | None = None,
                      hint: str = "", max_shots: int = 30) -> dict:
    shots = profile.get("shots") or []
    result = {
        "schema": "video-semantics-v1",
        "status": "UNOBSERVED",
        "provider": getattr(provider, "name", "") if provider else "",
        "analyzed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "shots": {},
        "counts": {"observed": 0, "unobserved": 0, "error": 0},
        "reason": "" if provider else "no vision provider configured",
        "boundary": "semantic fields only from a vision model; media statistics are not "
                    "relabelled as understanding",
    }
    for shot in shots[:max_shots]:
        shot_id = shot.get("shot_id", "")
        if provider is None:
            entry = _empty_shot(shot_id, "no vision provider configured")
        else:
            frames = (shot.get("evidence") or {}).get("frames") or []
            try:
                observed = provider.describe_shot(shot, frames, hint)
                entry = {
                    "shot_id": shot_id, "status": "OBSERVED",
                    "provenance": "vision_model",
                    "model": observed.get("_model") or getattr(provider, "name", ""),
                    "confidence": observed.get("confidence"),
                    "description": observed.get("description"),
                    "subjects": observed.get("subjects") or [],
                    "actions": observed.get("actions") or [],
                    "setting": observed.get("setting"),
                    "emotion": observed.get("emotion"),
                    "reason": "",
                }
            except Exception as exc:  # noqa: BLE001 - recorded, not hidden
                entry = _empty_shot(shot_id, f"{type(exc).__name__}: {exc}")
                entry["status"] = "ERROR"
        result["shots"][shot_id] = entry
        key = "observed" if entry["status"] == "OBSERVED" else (
            "error" if entry["status"] == "ERROR" else "unobserved")
        result["counts"][key] += 1
    observed = result["counts"]["observed"]
    if observed and observed == len(result["shots"]):
        result["status"] = "OBSERVED"
    elif observed:
        result["status"] = "PARTIAL"
    elif result["counts"]["error"]:
        result["status"] = "ERROR"
    return result


def attach_to_catalog(catalog: list[dict], semantics: dict) -> None:
    for shot in catalog:
        shot["semantic"] = (semantics.get("shots") or {}).get(shot["shot_id"]) or {
            "status": "UNOBSERVED", "reason": "not analyzed"}


def semantics_summary(semantics: dict) -> dict:
    return {"status": semantics.get("status"), "provider": semantics.get("provider"),
            "counts": semantics.get("counts"), "reason": semantics.get("reason", "")}
