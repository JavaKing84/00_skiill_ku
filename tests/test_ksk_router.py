#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests: model routing, real OpenAI-compatible HTTP call, cache, vision guard, budget."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.router import ModelRouter, NoVisionProvider  # noqa: E402
from ksk_platform.state import TaskStore, new_id  # noqa: E402

REQUESTS = {"models": 0, "chat": 0}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, code: int, payload: dict):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/models":
            REQUESTS["models"] += 1
            self._json(200, {"data": [{"id": "text-model"}, {"id": "vision-model"}]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/chat/completions":
            REQUESTS["chat"] += 1
            auth = self.headers.get("Authorization")
            if auth != "Bearer test-secret":
                self._json(401, {"error": "bad auth"})
                return
            model = payload.get("model")
            self._json(200, {
                "model": model,
                "choices": [{"message": {"content": f"hello from {model}"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            })
        else:
            self._json(404, {"error": "not found"})


def main() -> int:
    failures = []
    with tempfile.TemporaryDirectory() as td:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        os.environ["FAKE_KEY"] = "test-secret"
        cfg = {
            "budget": {"default_usd": 0.01},
            "providers": {
                "local": {"type": "local", "models": {
                    "rule-based": {"kind": "text", "supports_vision": False,
                                   "price_in": 0, "price_out": 0}}},
                "fake": {"type": "openai_compatible",
                         "base_url": f"http://127.0.0.1:{port}",
                         "api_key_env": "FAKE_KEY",
                         "models": {
                             "text-model": {"kind": "text", "supports_vision": False,
                                            "context": 1000, "price_in": 1.0, "price_out": 2.0},
                             "vision-model": {"kind": "text", "supports_vision": True,
                                              "context": 1000, "price_in": 1.0, "price_out": 2.0},
                         }},
            },
            "routes": {
                "text.easy": ["fake/text-model", "local/rule-based"],
                "text.planning": ["fake/text-model"],
                "vision.image": ["fake/vision-model"],
                "text.only": ["fake/text-model"],
                "fallback": ["local/rule-based"],
            },
        }
        cfg_path = Path(td) / "models.yaml"
        cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        store = TaskStore(Path(td) / "router.db")
        wid = new_id("wf")
        store.create_workflow("router", {"tasks": []}, {"inputs": {}, "budget_usd": 0.01},
                              workflow_id=wid)
        router = ModelRouter(store, cfg_path)

        probe = router.probe()
        fake = next(p for p in probe["providers"] if p["provider"] == "fake")
        if fake["status"] != "CONNECTED" or "text-model" not in fake["configured_models_found"]:
            failures.append(f"probe failed: {fake}")

        r1 = router.complete("text.easy", [{"role": "user", "content": "hi"}],
                             workflow_id=wid, task_id="t1", use_cache=True)
        if r1["text"] != "hello from text-model" or r1["provider"] != "fake":
            failures.append(f"text route failed: {r1}")
        if abs(r1["cost_usd"] - 0.00002) > 1e-9:
            failures.append(f"cost wrong: {r1['cost_usd']}")
        if r1["cached"]:
            failures.append("first call should not be cached")

        before = REQUESTS["chat"]
        r2 = router.complete("text.easy", [{"role": "user", "content": "hi"}],
                             workflow_id=wid, task_id="t2", use_cache=True)
        if not r2["cached"] or REQUESTS["chat"] != before:
            failures.append("cache did not prevent a second HTTP call")

        # real vision request to a model that declares vision support
        from PIL import Image
        img = Path(td) / "img.jpg"
        Image.new("RGB", (8, 8), (255, 0, 0)).save(img)
        rv = router.complete("vision.image", [{"role": "user", "content": "what is this?"}],
                             images=[str(img)], workflow_id=wid, task_id="t3")
        if "vision-model" not in rv["text"]:
            failures.append(f"vision route failed: {rv}")

        # text-only route must refuse images, not pretend to see
        try:
            router.complete("text.only", [{"role": "user", "content": "look"}],
                            images=[str(img)], workflow_id=wid)
            failures.append("text model accepted an image")
        except NoVisionProvider:
            pass

        # local fallback works with zero cost
        os.environ.pop("FAKE_KEY", None)
        router2 = ModelRouter(store, cfg_path)
        rl = router2.complete("text.easy", [{"role": "user", "content": "x"}],
                              local_handler=lambda messages: "local-answer",
                              workflow_id=wid)
        if not rl.get("local") or rl["text"] != "local-answer" or rl["cost_usd"] != 0:
            failures.append(f"local fallback failed: {rl}")

        # budget: a dedicated workflow with zero budget should not spend
        os.environ["FAKE_KEY"] = "test-secret"
        wid0 = new_id("wf")
        store.create_workflow("budget", {"tasks": []}, {"inputs": {}, "budget_usd": 0.0},
                              workflow_id=wid0)
        router3 = ModelRouter(store, cfg_path)
        try:
            router3.complete("text.planning", [{"role": "user", "content": "plan"}],
                             workflow_id=wid0)
            failures.append("budget limit not enforced")
        except Exception as exc:
            if "budget" not in str(exc).lower() and "no model route" not in str(exc).lower():
                failures.append(f"unexpected budget error: {exc}")

        stats = store.model_stats(wid)
        if stats["calls"] < 3 or stats["cost_usd"] <= 0:
            failures.append(f"token/cost stats missing: {stats}")
        status = router.status_report()
        if any("test-secret" in json.dumps(x) for x in status):
            failures.append("secret leaked in status report")
        server.shutdown()

    if failures:
        print("FAIL", failures)
        return 2
    print("PASS test_ksk_router: probe/http/usage/cost/cache/vision-guard/local/budget/no-secret")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
