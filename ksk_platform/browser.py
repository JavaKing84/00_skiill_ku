"""Headless Chrome DOM renderer for SPA pages.

The project already has real Chrome available, so this module uses Chrome's
``--dump-dom`` + ``--virtual-time-budget`` instead of adding Playwright or
Selenium.  It waits for JavaScript, returns the final DOM, kills the whole
process group on timeout, and always removes its temporary browser profile.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from .config import tool_env

CHROME_CANDIDATES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
_EMPTY_BODY = re.compile(r"<body[^>]*>\s*(?:<[^>]+>\s*)*</body>", re.I | re.S)


def find_chrome() -> str | None:
    for name in CHROME_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return None


def chrome_version(chrome: str | None = None) -> str:
    binary = chrome or find_chrome()
    if not binary:
        return ""
    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=10)
        return (out.stdout or out.stderr).strip()
    except Exception:
        return ""


def _target_uri(target: str) -> str:
    if target.startswith(("http://", "https://", "file://")):
        return target
    return Path(target).expanduser().resolve().as_uri()


def render_dom(target: str, *, timeout: float = 30, virtual_time_ms: int = 5000,
               chrome: str | None = None) -> dict:
    """Render a URL/local HTML with real Chrome and return the final DOM."""
    binary = chrome or find_chrome()
    started = time.time()
    result = {"ok": False, "html": "", "error": "", "error_kind": "",
              "browser": binary or "", "elapsed_ms": 0, "mode": "chrome-dump-dom"}
    if not binary:
        result.update(error="Chrome/Chromium not found", error_kind="no_browser")
        return result
    profile = tempfile.mkdtemp(prefix="ksk_chrome_")
    uri = _target_uri(target)
    cmd = [binary, "--headless=new", "--disable-gpu", "--no-sandbox",
           "--disable-dev-shm-usage", "--hide-scrollbars", "--dump-dom",
           f"--virtual-time-budget={max(500, int(virtual_time_ms))}",
           f"--user-data-dir={profile}", uri]
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=tool_env(), start_new_session=True)
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = proc.communicate()
            result.update(error=f"render timeout after {timeout}s", error_kind="timeout")
            return result
        html = stdout or ""
        result.update(html=html, exit=proc.returncode,
                      stderr=(stderr or "")[-2000:])
        if proc.returncode != 0:
            result.update(error=f"chrome exit {proc.returncode}", error_kind="chrome_exit")
        elif not html.strip() or _EMPTY_BODY.search(html):
            result.update(error="empty DOM", error_kind="empty_dom")
        else:
            result["ok"] = True
        return result
    finally:
        if proc and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                pass
        shutil.rmtree(profile, ignore_errors=True)
        result["elapsed_ms"] = int((time.time() - started) * 1000)
