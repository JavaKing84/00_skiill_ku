"""Design capability adapter for the vendored huashu-design v3.4.2 skill.

Two real execution paths:

* ``huashu_status_cap`` — verify the vendored bundle against UPSTREAM.json
  (file hashes, version, LICENSE), no network.
* ``huashu_render_check_cap`` — render an HTML page in real headless Chrome,
  capture a screenshot, and run static + visual checks (title/lang/viewport,
  img alt, tiny font sizes, blank screenshot, console errors).

The upstream ``scripts/design_lint.py`` is kept untouched; it needs Playwright,
which is not installed here, so it is reported as an optional stage rather than
faked.  Browser rendering and screenshot checks below do not claim "good taste";
they only measure verifiable facts.
"""
from __future__ import annotations

import hashlib
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import time
from html.parser import HTMLParser
from pathlib import Path

from .config import ROOT

BUNDLE = Path(os.environ.get(
    "KSK_HUASHU_DIR", ROOT / "03_design" / "huashu-design"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_bundle(bundle: str | Path | None = None) -> dict:
    root = Path(bundle or BUNDLE)
    manifest_path = root / "UPSTREAM.json"
    report = {"ok": False, "root": str(root), "version": "", "files": 0,
              "missing": [], "mismatched": [], "errors": []}
    if not manifest_path.exists():
        report["errors"].append("UPSTREAM.json missing; skill is not a verified bundle")
        return report
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        report["errors"].append(f"UPSTREAM.json invalid: {exc}")
        return report
    report["version"] = manifest.get("version", "")
    hashes = manifest.get("hashes") or {}
    for rel, expected in hashes.items():
        file = root / rel
        if not file.exists():
            report["missing"].append(rel)
            continue
        if _sha256(file) != expected:
            report["mismatched"].append(rel)
    report["files"] = len(hashes) - len(report["missing"]) - len(report["mismatched"])
    skill_md = root / "SKILL.md"
    if not skill_md.exists():
        report["errors"].append("SKILL.md missing")
    else:
        head = skill_md.read_text(encoding="utf-8", errors="replace")[:600]
        match = re.search(r'version:\s*"([^"]+)"', head)
        report["skill_version"] = match.group(1) if match else ""
        if report["skill_version"] != report["version"].lstrip("v"):
            report["errors"].append(
                f"SKILL.md version {report['skill_version']!r} != manifest {report['version']!r}")
    license_file = root / "LICENSE"
    if not license_file.exists():
        report["errors"].append("LICENSE missing")
    elif "MIT" not in license_file.read_text(encoding="utf-8", errors="replace")[:200]:
        report["errors"].append("LICENSE is not MIT")
    report["ok"] = (not report["missing"] and not report["mismatched"]
                    and not report["errors"])
    return report


class _StaticAudit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.lang = ""
        self.viewport = False
        self.images = []
        self.font_sizes = []
        self._in_title = False
        self._in_style = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "html":
            self.lang = attrs.get("lang", "")
        if tag == "title":
            self._in_title = True
        if tag == "meta" and attrs.get("name") == "viewport":
            self.viewport = True
        if tag == "img":
            self.images.append(attrs.get("alt"))
        if tag == "style":
            self._in_style = True
        style = attrs.get("style", "")
        self.font_sizes += [int(n) for n in re.findall(r"font-size:\s*(\d+)px", style)]

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag == "style":
            self._in_style = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data.strip()
        if self._in_style:
            self.font_sizes += [int(n) for n in
                                re.findall(r"font-size:\s*(\d+)px", data)]


def _chrome() -> str | None:
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def render_check(html_path: str | Path, out_dir: str | Path, *,
                 width: int = 1440, height: int = 900,
                 min_body: int = 14) -> dict:
    html_path = Path(html_path).resolve()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    findings: list[dict] = []
    text = html_path.read_text(encoding="utf-8", errors="replace")
    audit = _StaticAudit()
    audit.feed(text)
    if not audit.title:
        findings.append({"code": "missing_title", "severity": "red",
                         "message": "页面没有 <title>"})
    if not audit.lang:
        findings.append({"code": "missing_lang", "severity": "yellow",
                         "message": "<html> 缺少 lang"})
    if not audit.viewport:
        findings.append({"code": "missing_viewport", "severity": "red",
                         "message": "缺少 viewport meta，移动端会缩放错乱"})
    for i, alt in enumerate(audit.images):
        if alt is None:
            findings.append({"code": "img_without_alt", "severity": "yellow",
                             "message": f"第 {i + 1} 个 <img> 缺少 alt"})
            break
    tiny = sorted({n for n in audit.font_sizes if n < min_body})
    if tiny:
        findings.append({"code": "tiny_font", "severity": "red",
                         "message": f"字号小于 {min_body}px: {tiny[:5]}"})

    chrome = _chrome()
    shot = out / "screenshot.png"
    console_errors: list[str] = []
    render = {"ok": False, "browser": chrome or "", "screenshot": str(shot)}
    if not chrome:
        findings.append({"code": "no_browser", "severity": "red",
                         "message": "未找到 Chrome/Chromium，无法做真实渲染"})
    else:
        cmd = [chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
               "--hide-scrollbars", "--allow-file-access-from-files",
               f"--window-size={width},{height}", f"--screenshot={shot}",
               html_path.as_uri()]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            console_errors = [line.strip() for line in (proc.stderr or "").splitlines()
                              if "ERROR:CONSOLE" in line or "Uncaught" in line][:5]
            render.update({"ok": shot.exists(), "exit": proc.returncode,
                           "console_errors": console_errors,
                           "bytes": shot.stat().st_size if shot.exists() else 0})
        except subprocess.TimeoutExpired:
            render["error"] = "chrome timeout"
        except Exception as exc:  # noqa: BLE001
            render["error"] = f"{type(exc).__name__}: {exc}"
    if console_errors:
        findings.append({"code": "console_error", "severity": "red",
                         "message": f"控制台错误 {len(console_errors)} 条",
                         "evidence": console_errors})
    visual = {}
    if shot.exists():
        try:
            from PIL import Image, ImageStat
            image = Image.open(shot).convert("L")
            stat = ImageStat.Stat(image)
            visual = {"size": list(image.size), "mean": round(stat.mean[0], 2),
                      "stddev": round(stat.stddev[0], 2)}
            if stat.stddev[0] < 2.0:
                findings.append({"code": "blank_render", "severity": "red",
                                 "message": "截图近乎纯色，页面可能没有渲染出内容"})
            if list(image.size) != [width, height]:
                findings.append({"code": "viewport_mismatch", "severity": "yellow",
                                 "message": f"截图尺寸 {image.size} != {width}x{height}"})
        except Exception as exc:  # noqa: BLE001
            findings.append({"code": "visual_check_failed", "severity": "yellow",
                             "message": f"截图分析失败: {exc}"})
    red = sum(1 for f in findings if f["severity"] == "red")
    return {
        "schema": "design-render-check-v1",
        "html": str(html_path),
        "verdict": "FAIL" if red else "PASS",
        "red": red,
        "yellow": sum(1 for f in findings if f["severity"] == "yellow"),
        "findings": findings,
        "render": render,
        "visual": visual,
        "static": {"title": audit.title, "lang": audit.lang,
                   "viewport": audit.viewport, "images": len(audit.images)},
        "upstream_lint": {
            "status": "BLOCKED_OPTIONAL",
            "reason": "upstream scripts/design_lint.py needs playwright + chromium; "
                      "run it when those are installed",
        },
    }


def _write(report: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def huashu_status_cap(input_data: dict, ctx) -> dict:
    report = verify_bundle(input_data.get("bundle") or None)
    out = ctx.output_dir("design_bundle")
    report["report_path"] = str(_write(report, out / "bundle_status.json"))
    return report


def huashu_render_check_cap(input_data: dict, ctx) -> dict:
    out = ctx.output_dir("design_check")
    html = input_data.get("html")
    if input_data.get("html_content"):
        html = out / "page.html"
        Path(html).write_text(str(input_data["html_content"]), encoding="utf-8")
    if not html:
        raise ValueError("html path or html_content is required")
    path = Path(html)
    if not path.exists():
        raise FileNotFoundError(f"html not found: {path}")
    report = render_check(path, out,
                          width=int(input_data.get("width", 1440)),
                          height=int(input_data.get("height", 900)),
                          min_body=int(input_data.get("min_body", 14)))
    report["bundle"] = verify_bundle(input_data.get("bundle") or None)["ok"]
    report["report_path"] = str(_write(report, out / "render_check.json"))
    return report


def build_brief_html(title: str, text: str, source: str = "", engine: str = "") -> str:
    """Build a semantic, dependency-free HTML brief from real article text."""
    safe_title = html_lib.escape((title or "网页简报").strip()[:120])
    raw = (text or "").strip()
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?])\s+|(?<=\.)\s+", raw)
                 if s.strip()]
    chunks: list[str] = []
    buf: list[str] = []
    for sentence in sentences:
        buf.append(sentence)
        if sum(len(x) for x in buf) >= 180:
            chunks.append(" ".join(buf))
            buf = []
    if buf:
        chunks.append(" ".join(buf))
    chunks = chunks[:40] or [raw[:500]]
    paragraphs = "\n".join(f"    <p>{html_lib.escape(c)}</p>" for c in chunks)
    meta = " · ".join(x for x in (
        f"来源：{html_lib.escape(source)}" if source else "",
        f"抓取引擎：{html_lib.escape(engine)}" if engine else "",
        f"{len(raw)} 字",
    ) if x)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_title}</title>
  <style>
    body {{ font-family: "Noto Sans CJK SC", "PingFang SC", sans-serif;
            max-width: 860px; margin: 48px auto; padding: 0 24px;
            font-size: 16px; line-height: 1.85; color: #1b1b1b; background: #fff; }}
    h1 {{ font-size: 34px; line-height: 1.3; margin: 0 0 8px; }}
    .meta {{ color: #666; font-size: 14px; margin: 0 0 28px; }}
    p {{ margin: 0 0 16px; }}
    footer {{ margin-top: 36px; color: #888; font-size: 14px;
              border-top: 1px solid #e5e5e5; padding-top: 12px; }}
  </style>
</head>
<body>
  <h1>{safe_title}</h1>
  <p class="meta">{meta}</p>
{paragraphs}
  <footer>由 Crawler Agent 抽取正文，Design Agent 生成并校验；不含外部资源。</footer>
</body>
</html>
"""


def brief_render_cap(input_data: dict, ctx) -> dict:
    """Cross-agent entry: Crawler article -> HTML brief -> real Chrome check."""
    article = input_data.get("article") or {}
    if not isinstance(article, dict):
        article = {}
    text = str(input_data.get("text") or article.get("text") or "")
    if not text.strip():
        raise ValueError("design.brief_render needs article.text or text")
    title = str(input_data.get("title") or article.get("title") or "网页简报")
    source = str(input_data.get("source") or article.get("url")
                 or article.get("file") or "")
    engine = str(article.get("engine") or "")
    out = ctx.output_dir("design_brief")
    brief = out / "brief.html"
    brief.write_text(build_brief_html(title, text, source, engine), encoding="utf-8")
    report = render_check(brief, out,
                          width=int(input_data.get("width", 1440)),
                          height=int(input_data.get("height", 900)),
                          min_body=int(input_data.get("min_body", 14)))
    report.update({"schema": "design-brief-v1", "title": title,
                   "chars": len(text), "source": source, "engine": engine,
                   "text": text[:4000], "html": str(brief)})
    report["report_path"] = str(_write(report, out / "brief_check.json"))
    return report
