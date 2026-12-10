#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dual-model routing tests with real HTTP servers (no campus credentials).

Covers what the campus services cannot be assumed to do:
* primary timeout -> fallback model, without losing the request;
* primary HTTP 401 -> fallback, failure classified as an HTTP-stage error;
* both down -> local rule-based result, never a fake success;
* probe classifies dns / network / http / config stages;
* no key means UNCONFIGURED, not CONNECTED.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.router import ModelRouter, ModelUnavailable  # noqa: E402
from ksk_platform.state import TaskStore, new_id  # noqa: E402

failures: list[str] = []
checks = 0
HITS = {"primary": 0, "fallback": 0, "bad": 0}


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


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
            self._json(200, {"data": [{"id": "qwen-a"}, {"id": "qwen-b"}]})
        elif self.path == "/bad/models":
            self._json(401, {"error": "Unauthorized"})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        auth = self.headers.get("Authorization", "")
        if auth == "Bearer primary-key":
            HITS["primary"] += 1
            time.sleep(1.2)  # forces the router's 0.3s timeout
            self._json(200, {"model": payload.get("model"),
                             "choices": [{"message": {"content": "primary too slow"}}],
                             "usage": {"prompt_tokens": 5, "completion_tokens": 3}})
        elif auth == "Bearer fallback-key":
            HITS["fallback"] += 1
            self._json(200, {"model": payload.get("model"),
                             "choices": [{"message": {"content": json.dumps({"ok": True})}}],
                             "usage": {"prompt_tokens": 7, "completion_tokens": 4}})
        else:
            HITS["bad"] += 1
            self._json(401, {"error": "bad key"})


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"

        cfg = {
            "budget": {"default_usd": 0.01},
            "providers": {
                "local": {"type": "local", "models": {
                    "rule-based": {"kind": "text", "supports_vision": False,
                                   "price_in": 0, "price_out": 0}}},
                "qwen_primary": {"type": "openai_compatible", "base_url": base,
                                 "api_key_env": "P_FAKE_KEY", "timeout_sec": 0.3,
                                 "models": {"qwen-a": {"kind": "text",
                                                       "supports_vision": False,
                                                       "price_in": 0, "price_out": 0}}},
                "qwen_fallback": {"type": "openai_compatible", "base_url": base,
                                  "api_key_env": "F_FAKE_KEY", "timeout_sec": 5,
                                  "models": {"qwen-b": {"kind": "text",
                                                        "supports_vision": False,
                                                        "price_in": 0, "price_out": 0}}},
                "broken": {"type": "openai_compatible", "base_url": base + "/bad",
                           "api_key_env": "B_FAKE_KEY", "timeout_sec": 2,
                           "models": {"qwen-b": {"kind": "text",
                                                 "supports_vision": False,
                                                 "price_in": 0, "price_out": 0}}},
            },
            "routes": {
                "text.planning": ["qwen_primary/qwen-a", "qwen_fallback/qwen-b",
                                  "local/rule-based"],
                "text.code": ["broken/qwen-b", "qwen_fallback/qwen-b", "local/rule-based"],
            },
        }
        cfg_path = Path(td) / "models.yaml"
        cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        store = TaskStore(Path(td) / "db.sqlite")
        os.environ["P_FAKE_KEY"] = "primary-key"
        os.environ["F_FAKE_KEY"] = "fallback-key"
        os.environ["B_FAKE_KEY"] = "wrong-key"
        router = ModelRouter(store, cfg_path)

        # 1) timeout failover -------------------------------------------------
        started = time.time()
        result = router.complete("text.planning", [{"role": "user", "content": "plan"}],
                                 use_cache=False)
        elapsed = time.time() - started
        check(result["provider"] == "qwen_fallback" and result["model"] == "qwen-b",
              f"primary timeout -> fallback ({result['provider']}/{result['model']})")
        check(result.get("fallback") is True, "fallback flag is recorded")
        check(elapsed < 2.0, f"failover happened before the slow response ({elapsed:.2f}s)")
        check(HITS["primary"] == 1 and HITS["fallback"] == 1,
              f"both models were actually called ({HITS})")
        stats = store.model_stats(None)
        check(stats["calls"] >= 1, f"model call persisted to the store ({stats})")

        # 2) HTTP 401 is an http-stage failure, then fallback -----------------
        HITS.update({"primary": 0, "fallback": 0, "bad": 0})
        result = router.complete("text.code", [{"role": "user", "content": "code"}],
                                 use_cache=False)
        check(result["provider"] == "qwen_fallback" and HITS["bad"] == 1,
              "401 from the first route falls through to the next model")

        # 3) JSON mode passes through and is parseable ------------------------
        parsed = json.loads(result["text"])
        check(parsed.get("ok") is True, "JSON-mode response is preserved")

        # 4) probe stage classification ---------------------------------------
        probe = router.probe()
        by_name = {p["provider"]: p for p in probe["providers"]}
        check(by_name["qwen_primary"]["status"] == "CONNECTED"
              and by_name["qwen_primary"]["http_status"] == 200,
              "probe reports HTTP 200 for a reachable primary")
        check(by_name["broken"]["status"] == "FAIL"
              and by_name["broken"]["stage"] == "http"
              and by_name["broken"]["http_status"] == 401,
              f"probe classifies 401 as http stage: {by_name['broken']}")
        check(by_name["local"]["status"] == "LOCAL_OK", "local provider is never probed as remote")

        # 5) missing key -> UNCONFIGURED, not CONNECTED ------------------------
        os.environ.pop("P_FAKE_KEY")
        fresh = ModelRouter(TaskStore(Path(td) / "db2.sqlite"), cfg_path)
        probe2 = {p["provider"]: p for p in fresh.probe()["providers"]}
        check(probe2["qwen_primary"]["status"] == "UNCONFIGURED"
              and probe2["qwen_primary"].get("stage") == "config",
              "missing API key is UNCONFIGURED with stage=config")

        # 6) all remote routes down -> local result, never fake success -------
        os.environ["P_FAKE_KEY"] = "wrong-key"
        os.environ["F_FAKE_KEY"] = "wrong-key"
        down = ModelRouter(TaskStore(Path(td) / "db3.sqlite"), cfg_path)
        local = down.complete("text.planning", [{"role": "user", "content": "plan"}],
                              local_handler=lambda msgs: "local-plan", use_cache=False)
        check(local.get("local") is True and local["text"] == "local-plan",
              "all remote failures degrade to the local rule-based model")
        check(local.get("fallback") is True, "degradation is flagged as fallback")

        # 7) no available route and no local fallback -> explicit error ------
        cfg2 = dict(cfg)
        cfg2["routes"] = {"text.planning": ["qwen_primary/qwen-a"]}
        cfg2_path = Path(td) / "models_no_local.yaml"
        cfg2_path.write_text(yaml.safe_dump(cfg2), encoding="utf-8")
        hard = ModelRouter(TaskStore(Path(td) / "db4.sqlite"), cfg2_path)
        os.environ.pop("P_FAKE_KEY")
        try:
            hard.complete("text.planning", [{"role": "user", "content": "x"}], use_cache=False)
            check(False, "missing provider should raise ModelUnavailable")
        except ModelUnavailable as exc:
            check("no model route succeeded" in str(exc), f"explicit failure: {str(exc)[:80]}")

        server.shutdown()

    if failures:
        print(f"\nFAILED {len(failures)}/{checks}:")
        for f in failures:
            print("  -", f)
        return 2
    print(f"\nPASS test_ksk_college_models: {checks} checks (timeout/401/json/probe/"
          "unconfigured/local-degrade/explicit-failure)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
