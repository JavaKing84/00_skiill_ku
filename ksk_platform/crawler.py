"""Crawler runtime bridge.

``crawler.extract_article`` keeps calling the original script through the
generic subprocess adapter.  Downstream agents need the full text in-memory,
so ``crawler.article_json`` wraps the same script, reads the ``--out`` file and
returns structured JSON that a DAG can pass to Design or Video.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

from .config import ROOT, python_exe, tool_env

SCRIPT = ROOT / "01_crawler" / "scripts" / "extract_article.py"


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
