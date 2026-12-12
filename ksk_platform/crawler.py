"""Crawler runtime bridge.

``crawler.extract_article`` keeps calling the original script through the
generic subprocess adapter.  Downstream agents need the full text in-memory,
so ``crawler.article_json`` wraps the same script, reads the ``--out`` file and
returns structured JSON that a DAG can pass to Design or Video.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .browser import render_dom
from .config import ROOT, python_exe, tool_env
from .executor import CapabilityBlocked
from .stealth.runner import stealth_fetch_cap

SCRIPT = ROOT / "01_crawler" / "scripts" / "extract_article.py"
SAFE_BLOCKERS = ("captcha", "login_wall", "access_denied", "risk_control")


def site_profiles() -> dict:
    path = ROOT / "config" / "crawler_sites.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("profiles") or {}


def stealth_config() -> dict:
    """config/crawler_sites.yaml 里的 stealth 段（默认 mode=auto）。"""
    path = ROOT / "config" / "crawler_sites.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    return data.get("stealth") or {}


def stealth_mode(input_data: dict | None = None) -> str:
    """off / auto / force。

    ``auto``（默认）只在**确实装了反检测内核或配了打码 key** 时才升级到 stealth 层：
    这样没装任何东西的机器仍然得到诚实的 NEEDS_HUMAN，而不是一个假装在解决问题的
    空转；装好之后同一条链路自动变强。
    """
    explicit = str((input_data or {}).get("stealth") or "").strip().lower()
    if explicit in ("off", "false", "0", "no"):
        return "off"
    if explicit in ("force", "on", "true", "1", "yes"):
        return "force"
    mode = (os.environ.get("KSK_STEALTH") or stealth_config().get("mode") or "auto").lower()
    if mode in ("off", "force"):
        return mode
    from .stealth.engines import resolve_chain
    from .stealth.solvers import available_solvers

    strong = [spec.id for spec in resolve_chain("auto") if spec.id != "playwright"]
    api_solvers = [row for row in available_solvers()
                   if row["id"] not in ("click", "human") and row["configured"]]
    return "auto" if (strong or api_solvers) else "off"


def _stealth_attempt(url: str, input_data: dict, ctx) -> dict:
    """把 stealth 层结果翻译成 extract_any 的返回结构。"""
    payload = {"url": url,
               "engine": input_data.get("engine") or stealth_config().get("engine") or "auto",
               "solver": input_data.get("solver") or stealth_config().get("solver") or "auto",
               "headless": bool(input_data.get("headless", True)),
               "profile": input_data.get("profile") or None,
               "locale": input_data.get("locale") or stealth_config().get("locale") or "zh-CN",
               "wait_ms": input_data.get("wait_ms"),
               "screenshot": bool(input_data.get("screenshot", True))}
    report = stealth_fetch_cap({k: v for k, v in payload.items() if v is not None}, ctx)
    report.update({"kind": "stealth", "profile": "stealth",
                   "status": "OK" if report.get("chars", 0) >= 200 else "EMPTY"})
    return report


def select_profile(report: dict) -> dict:
    """Pick a site adapter profile from real probe facts, never from a domain list."""
    profiles = site_profiles()
    blockers = report.get("blockers") or {}
    if any(blockers.get(name) for name in SAFE_BLOCKERS):
        pid = "stop"
    elif report.get("render_layer") == "ssr" and report.get("structured_data"):
        pid = "ssr"
    elif report.get("render_layer") == "spa-shell":
        pid = "spa"
    elif int(report.get("visible_text_chars") or 0) >= 800:
        pid = "static"
    else:
        pid = "generic"
    spec = dict(profiles.get(pid) or {})
    spec.update({"id": pid})
    return spec


def _extract_module():
    scripts = str(ROOT / "01_crawler" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import extract_article  # noqa: WPS433
    return extract_article


def _title_from_html(raw: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", raw or "", re.I | re.S)
    return re.sub(r"\s+", " ", match.group(1)).strip()[:160] if match else ""


def _blocked_names(report: dict) -> list[str]:
    blockers = report.get("blockers") or {}
    return [name for name in SAFE_BLOCKERS if blockers.get(name)]


def spa_render_cap(input_data: dict, ctx) -> dict:
    """Render a SPA with real Chrome and extract the rendered article text."""
    url = str(input_data.get("url") or "")
    file = str(input_data.get("file") or "")
    if not url and not file:
        raise ValueError("crawler.spa_render needs url or file")
    target = url or str(Path(file).expanduser().resolve())
    rendered = render_dom(
        target,
        timeout=float(input_data.get("timeout") or 30),
        virtual_time_ms=int(input_data.get("wait_ms") or 5000),
    )
    if not rendered["ok"]:
        raise RuntimeError(
            f"SPA_RENDER_FAILED:{rendered['error_kind']}: {rendered['error']}")
    extract_article = _extract_module()
    text, engine = extract_article.extract(rendered["html"], "builtin")
    out = ctx.output_dir("crawler_render")
    html_path = out / "rendered.html"
    text_path = out / "article.txt"
    html_path.write_text(rendered["html"], encoding="utf-8")
    text_path.write_text(text, encoding="utf-8")
    return {"url": url, "file": file, "kind": "spa", "title": _title_from_html(rendered["html"]),
            "text": text, "chars": len(text), "engine": engine,
            "html_chars": len(rendered["html"]), "browser": rendered["browser"],
            "elapsed_ms": rendered["elapsed_ms"],
            "wait_ms": int(input_data.get("wait_ms") or 5000),
            "status": "OK" if text.strip() else "EMPTY",
            "html_path": str(html_path), "text_path": str(text_path)}


def extract_any_cap(input_data: dict, ctx) -> dict:
    """Unified Crawler entry: local file, SSR, SPA render, captcha stop, empty body."""
    url = str(input_data.get("url") or "")
    file = str(input_data.get("file") or "")
    if not url and not file:
        raise ValueError("crawler.extract_any needs url or file")
    if file:
        path = Path(file).expanduser().resolve()
        raw = path.read_text(encoding="utf-8", errors="replace")
        text, engine = _extract_module().extract(raw, str(input_data.get("engine") or "auto"))
        return {"url": "", "file": str(path), "kind": "local", "title": _title_from_html(raw),
                "text": text, "chars": len(text), "engine": engine,
                "status": "OK" if text.strip() else "EMPTY", "profile": "local"}

    scripts = str(ROOT / "01_crawler" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import probe_site  # noqa: WPS433
    probe = probe_site.probe(url)
    if not probe.get("http_status"):
        raise RuntimeError(f"NETWORK_ERROR: {probe.get('error') or probe}")
    blocked = _blocked_names(probe)
    if blocked:
        mode = stealth_mode(input_data)
        if mode != "off":
            try:
                return _stealth_attempt(url, input_data, ctx)
            except CapabilityBlocked as exc:
                raise CapabilityBlocked(
                    f"NEEDS_HUMAN: {','.join(blocked)} detected at {url}; stealth 层未能通过：{exc}")
        raise CapabilityBlocked(
            f"NEEDS_HUMAN: {','.join(blocked)} detected at {url}; "
            f"stealth 层未启用（ksk stealth status 查看还缺什么）")
    layer = probe.get("render_layer") or "unknown"
    profile = select_profile(probe)
    if layer == "spa-shell" or (int(probe.get("visible_text_chars") or 0) < 200
                                and int(probe.get("script_tags") or 0) > 0):
        rendered = spa_render_cap({"url": url, "wait_ms": input_data.get("wait_ms", 5000),
                                   "timeout": input_data.get("timeout", 30)}, ctx)
        rendered.update({"profile": profile, "http_status": probe.get("http_status")})
        if rendered["chars"] < 200 and stealth_mode(input_data) != "off":
            try:
                return _stealth_attempt(url, input_data, ctx)
            except CapabilityBlocked as exc:
                rendered["notes"] = f"stealth 也未能通过：{exc}"[:300]
        return rendered
    data = article_json_cap({"url": url,
                             "engine": input_data.get("engine", "auto")}, ctx)
    data.update({"kind": "ssr" if layer == "ssr" else "static",
                 "profile": profile, "http_status": probe.get("http_status"),
                 "status": "OK" if data["text"].strip() else "EMPTY"})
    return data


def site_probe_cap(input_data: dict, ctx) -> dict:
    url = str(input_data.get("url") or "").strip()
    if not url:
        raise ValueError("crawler.site_probe needs a public url")
    scripts = str(ROOT / "01_crawler" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import probe_site  # noqa: WPS433

    report = probe_site.probe(url, api=bool(input_data.get("api")))
    profile = select_profile(report)
    out = ctx.output_dir("crawler_probe")
    payload = {"schema": "crawler-site-probe-v1", "probe": report, "profile": profile}
    path = out / "site_probe.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"url": url, "ok": bool(report.get("ok")),
            "http_status": report.get("http_status"),
            "render_layer": report.get("render_layer", ""),
            "visible_text_chars": report.get("visible_text_chars", 0),
            "blockers": report.get("blockers", {}),
            "structured_data": report.get("structured_data", {}),
            "profile": profile, "report_path": str(path)}


def _html_title(html_path: Path) -> str:
    try:
        raw = html_path.read_text(encoding="utf-8", errors="replace")[:20000]
    except OSError:
        return ""
    match = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else ""


def article_json_cap(input_data: dict, ctx) -> dict:
    """Run the real extractor and return the complete article text."""
    url = str(input_data.get("url") or "")
    file = str(input_data.get("file") or "")
    if not url and not file:
        raise ValueError("crawler.article_json needs url or file")
    if file:
        file = str(Path(file).expanduser().resolve())
        if not Path(file).exists():
            raise FileNotFoundError(f"local HTML not found: {file}")

    out_dir = ctx.output_dir("crawler")
    text_path = out_dir / "article.txt"
    json_path = out_dir / "article.json"
    cmd = [python_exe(), str(SCRIPT)]
    cmd += ["--url", url] if url else ["--file", file]
    cmd += ["--engine", str(input_data.get("engine") or "auto"),
            "--out", str(text_path), "--json", str(json_path)]

    started = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                          cwd=str(ROOT), env=tool_env())
    if not text_path.exists():
        raise RuntimeError(
            f"extract_article failed (exit={proc.returncode}): "
            f"{(proc.stderr or proc.stdout)[-500:]}")

    text = text_path.read_text(encoding="utf-8", errors="replace")
    meta = {}
    if json_path.exists():
        try:
            meta = json.loads(json_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
    title = _html_title(Path(file)) if file else ""
    if not title:
        title = urlparse(url).netloc if url else Path(file).stem
    return {
        "title": title,
        "url": url,
        "file": file,
        "text": text,
        "chars": len(text),
        "engine": meta.get("engine", ""),
        "sufficient": bool(meta.get("sufficient", len(text) >= 200)),
        "http_status": meta.get("http_status"),
        "elapsed_ms": int((time.time() - started) * 1000),
        "text_path": str(text_path),
        "json_path": str(json_path) if json_path.exists() else "",
    }
