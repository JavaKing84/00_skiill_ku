"""Independent pre-publish gate.

Editing and publishing are different legal acts.  The editor may produce a draft
from ``UNKNOWN``/``LICENSE_REQUIRED`` material, but the publisher refuses to
mark a cut publishable until every asset in the EDL — and the music actually in
the mix — has a use-level clearance for ``publish`` (or ``commercial_publish``).

The check never deletes the project: it returns a report that blocks the
release while keeping the finished cut, EDL and QC artifacts.
"""
from __future__ import annotations

from pathlib import Path

from ..licensing import AssetRecord, LicenseLedger, Use, build_record, decide

KNOWN_PLATFORMS = {
    "douyin": "抖音：公开发布；需自行确认音乐与画面授权",
    "bilibili": "B站：公开发布；转载/二创规则以平台条款为准",
    "xiaohongshu": "小红书：公开发布",
    "wechat": "视频号：公开发布",
    "youtube": "YouTube：公开发布；Content ID 会匹配第三方音视频",
}


def check_publish(edl: dict, ledger: LicenseLedger, *, music_report: dict | None = None,
                  platform: str = "", monetized: bool = False) -> dict:
    platform = (platform or "").strip().lower()
    use = Use.COMMERCIAL_PUBLISH if monetized else Use.PUBLISH
    warnings: list[str] = []
    if not platform:
        warnings.append("未指定发布平台；按通用公开发布检查")
    elif platform not in KNOWN_PLATFORMS:
        warnings.append(f"未知平台 '{platform}'；按通用公开发布检查")

    assets: list[dict] = []
    blocked: list[dict] = []
    requirements: list[str] = []
    seen: set[str] = set()
    for seg in edl.get("segments") or []:
        path = seg.get("source_file") or seg.get("src")
        if not path or path in seen:
            continue
        seen.add(path)
        record = ledger.for_path(path)
        if record is None:
            record = build_record(path, {}, kind="video")
            warnings.append(f"EDL 中的素材不在授权台账中：{Path(path).name}（按 UNKNOWN 处理）")
        decision = decide(record, use)
        entry = {
            "path": str(path), "name": record.name, "status": record.status.value,
            "decision": decision, "license_type": record.license_type,
            "source_url": record.source_url, "proof_url": record.proof_url,
            "commercial_use": record.commercial_use,
            "modify_allowed": record.modify_allowed,
            "redistribute_allowed": record.redistribute_allowed,
        }
        assets.append(entry)
        if not decision["allowed"]:
            blocked.append(entry)
        requirements.extend(decision["requirements"])

    music_entry = None
    bgm_path = ((edl.get("bgm") or {}).get("path") or "").strip()
    if bgm_path:
        record = ledger.for_path(bgm_path)
        if record is None:
            record = build_record(bgm_path, (music_report or {}).get("license") or {},
                                  kind="audio")
        decision = decide(record, use)
        music_entry = {"path": bgm_path, "name": record.name, "status": record.status.value,
                       "decision": decision, "license_type": record.license_type,
                       "source_url": record.source_url, "proof_url": record.proof_url}
        if not decision["allowed"]:
            blocked.append(music_entry)
        requirements.extend(decision["requirements"])
    elif music_report and music_report.get("license"):
        # analyzed but withheld from the cut — clearly reported, not silently dropped
        rec = music_report["license"]
        music_entry = {"path": rec.get("path", ""), "name": rec.get("name", ""),
                       "status": rec.get("status", "UNKNOWN"),
                       "decision": {"allowed": False, "blocking": [
                           "music withheld from the cut: no publish clearance"]},
                       "included_in_cut": False}
        warnings.append("音乐已分析但未混入成片（授权不足）；成片使用已授权音源或静音")

    publish_allowed = not blocked
    return {
        "schema": "publish-check-v1",
        "platform": platform or "unspecified",
        "use": use.value,
        "monetized": bool(monetized),
        "publish_allowed": publish_allowed,
        "ok": publish_allowed,
        "blocked_count": len(blocked),
        "assets": assets,
        "music": music_entry,
        "blocked": blocked,
        "requirements": sorted(set(requirements)),
        "warnings": warnings,
        "platform_note": KNOWN_PLATFORMS.get(platform, "未登记平台；按通用规则处理"),
        "policy": "素材级阻断，不终止工程；未经授权不得标记为已授权；"
                  "禁止通过删除检查/伪造许可证/绕过平台访问限制发布",
        "project_preserved": True,
    }


def publish_markdown(report: dict) -> str:
    lines = ["# 发布前授权检查", "",
             f"- 平台：**{report['platform']}**（用途 {report['use']}）",
             f"- 结论：**{'允许标记为可发布' if report['publish_allowed'] else '阻止发布'}**",
             f"- 阻断素材数：{report['blocked_count']}",
             f"- 平台说明：{report['platform_note']}", "",
             "| 素材 | 状态 | 用途判定 | 阻断原因 |", "|---|---|---|---|"]
    rows = list(report["assets"])
    if report.get("music"):
        rows.append(report["music"])
    for row in rows:
        decision = row.get("decision") or {}
        lines.append(
            f"| {Path(row.get('path', '')).name} | {row.get('status')} | "
            f"{'允许' if decision.get('allowed') else '阻断'} | "
            f"{'；'.join(decision.get('blocking') or []) or '-'} |"
        )
    todos = [f"- {r}" for r in report["requirements"]] or ["- 无"]
    warns = [f"- {w}" for w in report["warnings"]] or ["- 无"]
    lines += ["", "## 待办", *todos, "", "## 提示", *warns]
    lines += ["", f"> {report['policy']}"]
    return "\n".join(lines) + "\n"
