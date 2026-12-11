#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Live probe for the two campus model services.

Stages are reported separately so "cannot connect" is never confused with
"wrong key" or "the model ignored an API feature":

  dns -> tcp -> http(s) -> auth -> basic chat -> json -> stream -> tools

Credentials come only from environment variables and are never printed or
written to the output file.  Run:

    KSK_QWEN_PRIMARY_API_KEY=... KSK_QWEN_FALLBACK_API_KEY=... \
      python scripts/probe_college_models.py

Without keys the script still records DNS/TCP/HTTP evidence and marks the
authenticated stages BLOCKED.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "_reports" / "delivery" / "evidence" / "COLLEGE_MODELS_PROBE.json"

SERVICES = {
    "primary": {
        "label": "模型 A · qwen3.8-27b（学院）",
        "base_url": os.environ.get("KSK_QWEN_PRIMARY_BASE_URL",
                                   "http://202.204.64.234:11434/v1"),
        "api_key_env": "KSK_QWEN_PRIMARY_API_KEY",
        "model": os.environ.get("KSK_QWEN_PRIMARY_MODEL", "qwen3.8-27b"),
    },
    "fallback": {
        "label": "模型 B · qwen3.6-35b-a3b（学院）",
        "base_url": os.environ.get("KSK_QWEN_FALLBACK_BASE_URL",
                                   "http://59.65.232.180:18000/v1"),
        "api_key_env": "KSK_QWEN_FALLBACK_API_KEY",
        "model": os.environ.get("KSK_QWEN_FALLBACK_MODEL", "qwen3.6-35b-a3b"),
    },
}

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _host_port(base: str) -> tuple[str, int]:
    rest = base.split("://", 1)[-1].split("/", 1)[0]
    host, _, port = rest.partition(":")
    return host, int(port or (443 if base.startswith("https") else 80))


def probe(service: dict) -> dict:
    host, port = _host_port(service["base_url"])
    started = time.time()
    result: dict = {
        "label": service["label"], "base_url": service["base_url"],
        "model": service["model"], "api_key_present": bool(os.environ.get(service["api_key_env"])),
        "stages": {},
    }
    stages = result["stages"]

    try:
        infos = socket.getaddrinfo(host, port)
        stages["dns"] = {"status": "PASS", "addresses": sorted({i[4][0] for i in infos})[:4]}
    except Exception as exc:
        stages["dns"] = {"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}
        result["verdict"] = "UNREACHABLE_DNS"
        return result

    try:
        with socket.create_connection((host, port), timeout=6):
            pass
        stages["tcp"] = {"status": "PASS"}
    except Exception as exc:
        stages["tcp"] = {"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}
        result["verdict"] = "UNREACHABLE_TCP"
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        return result

    key = os.environ.get(service["api_key_env"], "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    url = service["base_url"].rstrip("/") + "/models"
    try:
        req = urllib.request.Request(url, headers=headers)
        with OPENER.open(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", "replace")
            stages["http"] = {"status": "PASS", "http_status": resp.status,
                              "body_head": body[:200]}
    except urllib.error.HTTPError as exc:
        stages["http"] = {"status": "FAIL", "http_status": exc.code,
                          "error": f"HTTP {exc.code} {exc.reason}"}
        result["verdict"] = "UNAUTHORIZED" if exc.code in (401, 403) else "HTTP_ERROR"
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        return result
    except Exception as exc:
        stages["http"] = {"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}
        result["verdict"] = "HTTP_FAIL"
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        return result

    if not key:
        stages["auth"] = {"status": "BLOCKED", "detail": "API key env not set"}
        result["verdict"] = "NO_KEY"
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        return result
    stages["auth"] = {"status": "PASS"}

    # authenticated capability checks; only what is actually observed is recorded
    chat_url = service["base_url"].rstrip("/") + "/chat/completions"

    def call(payload: dict, timeout: int = 60):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(chat_url, data=data, method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        with OPENER.open(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")

    def try_stage(name: str, payload: dict):
        try:
            status, body = call(payload)
            parsed = json.loads(body)
            text = (parsed.get("choices") or [{}])[0].get("message", {}).get("content")
            stages[name] = {"status": "PASS" if status == 200 and text is not None else "PARTIAL",
                            "http_status": status, "text_head": str(text)[:200],
                            "usage": parsed.get("usage")}
            return text
        except Exception as exc:
            stages[name] = {"status": "FAIL", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            return None

    base_msgs = [{"role": "system", "content": "你是严格的测试助手，只回答一个词。"},
                 {"role": "user", "content": "回答 ok"}]
    try_stage("basic_chat", {"model": service["model"], "messages": base_msgs,
                             "max_tokens": 16, "temperature": 0})
    try_stage("multi_turn", {"model": service["model"], "messages": base_msgs + [
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "再说一次"}], "max_tokens": 16})
    try_stage("json_mode", {"model": service["model"], "messages": [
        {"role": "user", "content": "输出 {\"answer\": \"ok\"}，只输出 JSON"}],
        "response_format": {"type": "json_object"}, "max_tokens": 32})
    try_stage("tools", {"model": service["model"], "messages": [
        {"role": "user", "content": "北京天气？请调用工具"}],
        "tools": [{"type": "function", "function": {
            "name": "weather", "description": "查询天气",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                           "required": ["city"]}}}],
        "max_tokens": 64})

    # stream: check whether SSE chunks arrive
    try:
        payload = {"model": service["model"], "messages": base_msgs, "stream": True,
                   "max_tokens": 8}
        req = urllib.request.Request(chat_url, data=json.dumps(payload).encode(),
                                     method="POST", headers={
                                         "Content-Type": "application/json",
                                         "Authorization": f"Bearer {key}"})
        chunks = 0
        with OPENER.open(req, timeout=30) as resp:
            for _ in range(5):
                line = resp.readline()
                if not line:
                    break
                if line.startswith(b"data:"):
                    chunks += 1
        stages["stream"] = {"status": "PASS" if chunks else "PARTIAL", "sse_chunks": chunks}
    except Exception as exc:
        stages["stream"] = {"status": "FAIL", "error": f"{type(exc).__name__}: {str(exc)[:160]}"}

    result["verdict"] = "TESTED_WITH_KEY"
    result["elapsed_ms"] = int((time.time() - started) * 1000)
    return result


def main() -> int:
    report = {
        "schema": "college-models-probe-v1",
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "note": "no credential is written; absent key => authenticated stages BLOCKED",
        "services": {},
    }
    for name, service in SERVICES.items():
        report["services"][name] = probe(service)
        s = report["services"][name]
        print(f"[{name}] {s['verdict']} | stages: "
              + ", ".join(f"{k}={v['status']}" for k, v in s["stages"].items()))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
