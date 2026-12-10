"""Model routing, cost accounting, cache and fallback.

Rules enforced here:
* only explicitly declared vision models receive images;
* a missing API key means the provider is unavailable, not "connected";
* local rule-based routing always works with zero cost;
* budget is checked per workflow before each call.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

import yaml

from .config import MODEL_CONFIG_PATH
from .state import TaskStore


class NoRoute(RuntimeError):
    pass


class NoVisionProvider(NoRoute):
    pass


class ModelUnavailable(RuntimeError):
    pass


class BudgetExceeded(ModelUnavailable):
    pass


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = len(re.findall(r"[\u3400-\u9fff]", text))
    words = len(re.findall(r"[A-Za-z0-9_]+", text))
    other = len(text) - cjk - sum(len(w) for w in re.findall(r"[A-Za-z0-9_]+", text))
    return max(1, cjk + words + int(other * 0.25))


class ModelRouter:
    def __init__(self, store: TaskStore, config_path: str | Path | None = None):
        self.store = store
        self.config_path = Path(config_path or MODEL_CONFIG_PATH)
        self.config = self._load()
        self._probe_cache: dict | None = None

    def _load(self) -> dict:
        if not self.config_path.exists():
            raise FileNotFoundError(f"model config not found: {self.config_path}")
        return yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}

    # ---------------------------------------------------------------- metadata
    def _model(self, ref: str) -> tuple[str, dict, str, dict]:
        if "/" in ref:
            provider_name, model_id = ref.split("/", 1)
        else:
            provider_name, model_id = "", ref
        providers = self.config.get("providers") or {}
        if provider_name:
            provider = providers.get(provider_name) or {}
            model = (provider.get("models") or {}).get(model_id)
            if not provider or not model:
                raise NoRoute(f"unknown model ref: {ref}")
            return provider_name, provider, model_id, model
        for pname, provider in providers.items():
            model = (provider.get("models") or {}).get(model_id)
            if model:
                return pname, provider, model_id, model
        raise NoRoute(f"unknown model ref: {ref}")

    def _api_key(self, provider: dict) -> str | None:
        env = provider.get("api_key_env")
        return os.environ.get(env) if env else None

    def _base_url(self, provider: dict) -> str | None:
        env_name = provider.get("base_url_env")
        if env_name and os.environ.get(env_name):
            return os.environ[env_name]
        return provider.get("base_url")

    def model_available(self, ref: str) -> bool:
        try:
            pname, provider, _, _ = self._model(ref)
        except NoRoute:
            return False
        if provider.get("type") == "local":
            return True
        return bool(self._api_key(provider)) and bool(self._base_url(provider))

    def route(self, task_type: str, needs_vision: bool = False) -> tuple[str, dict, str, dict]:
        routes = self.config.get("routes") or {}
        candidates = routes.get(task_type) or routes.get("fallback") or []
        errors = []
        for ref in candidates:
            try:
                pname, provider, model_id, model = self._model(ref)
            except NoRoute as exc:
                errors.append(str(exc))
                continue
            if needs_vision and not model.get("supports_vision"):
                errors.append(f"{ref}: no vision support")
                continue
            if not self.model_available(ref):
                errors.append(f"{ref}: provider not configured")
                continue
            return pname, provider, model_id, model
        if needs_vision:
            raise NoVisionProvider(
                "no configured vision model. Declare a real vision provider in "
                "ksk_platform/config/models.yaml; text models are never used for images."
            )
        raise NoRoute(f"no available model for {task_type}: {errors}")

    def status_report(self) -> list[dict]:
        out = []
        for pname, provider in (self.config.get("providers") or {}).items():
            key_env = provider.get("api_key_env")
            for model_id, model in (provider.get("models") or {}).items():
                out.append({
                    "ref": f"{pname}/{model_id}",
                    "provider": pname,
                    "model": model_id,
                    "kind": model.get("kind"),
                    "supports_vision": bool(model.get("supports_vision")),
                    "configured": self.model_available(f"{pname}/{model_id}"),
                    "api_key_env": key_env,
                    "api_key_present": bool(os.environ.get(key_env)) if key_env else True,
                    "price_in": model.get("price_in"),
                    "price_out": model.get("price_out"),
                })
        return out

    def probe(self) -> dict:
        """Query provider /models endpoints when keys exist. No secret is printed.

        Each failure is classified into a stage (dns / network / http) so an
        unreachable campus host is not mistaken for bad credentials.
        """
        if self._probe_cache is not None:
            return self._probe_cache
        results = []
        for pname, provider in (self.config.get("providers") or {}).items():
            if provider.get("type") != "openai_compatible":
                results.append({"provider": pname, "status": "LOCAL_OK"})
                continue
            results.append(self.probe_provider(pname, provider))
        self._probe_cache = {"providers": results, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        return self._probe_cache

    def probe_provider(self, pname: str, provider: dict) -> dict:
        key, base = self._api_key(provider), self._base_url(provider)
        if not key or not base:
            return {"provider": pname, "status": "UNCONFIGURED",
                    "stage": "config",
                    "detail": f"missing {provider.get('api_key_env') or 'base_url'}"}
        url = base.rstrip("/") + "/models"
        timeout = float(provider.get("timeout_sec", 20))
        started = time.time()
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                data = json.loads(resp.read().decode("utf-8"))
            ids = [m.get("id") for m in data.get("data", []) if m.get("id")]
            configured = list((provider.get("models") or {}).keys())
            return {
                "provider": pname, "status": "CONNECTED", "stage": "http",
                "http_status": status,
                "latency_ms": int((time.time() - started) * 1000),
                "models_returned": ids[:50],
                "configured_models_found": [m for m in configured if m in ids],
                "configured_models_missing": [m for m in configured if m not in ids],
            }
        except urllib.error.HTTPError as exc:
            return {"provider": pname, "status": "FAIL", "stage": "http",
                    "http_status": exc.code,
                    "latency_ms": int((time.time() - started) * 1000),
                    "error": f"HTTP {exc.code} {exc.reason}"}
        except urllib.error.URLError as exc:
            reason = exc.reason
            stage = "dns" if isinstance(reason, socket.gaierror) else "network"
            return {"provider": pname, "status": "FAIL", "stage": stage,
                    "latency_ms": int((time.time() - started) * 1000),
                    "error": f"{type(reason).__name__}: {reason}"}
        except Exception as exc:
            return {"provider": pname, "status": "FAIL", "stage": "unknown",
                    "latency_ms": int((time.time() - started) * 1000),
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}"}

    # ------------------------------------------------------------------ costs
    @staticmethod
    def cost_usd(model: dict, prompt_tokens: int, completion_tokens: int) -> float:
        return round(
            prompt_tokens / 1_000_000 * float(model.get("price_in", 0))
            + completion_tokens / 1_000_000 * float(model.get("price_out", 0)), 8
        )

    def _budget(self, workflow_id: str | None) -> float:
        default = float((self.config.get("budget") or {}).get("default_usd", 2.0))
        if not workflow_id:
            return default
        wf = self.store.get_workflow(workflow_id)
        if not wf:
            return default
        return float(wf.get("context", {}).get("budget_usd", default))

    # ---------------------------------------------------------------- complete
    def complete(self, task_type: str, messages: list[dict], *, images: list[str] | None = None,
                 json_mode: bool = False, workflow_id: str | None = None,
                 task_id: str | None = None, max_tokens: int = 2000,
                 local_handler: Callable[[list[dict]], str] | None = None,
                 use_cache: bool = True) -> dict:
        needs_vision = bool(images)
        errors = []
        for ref in (self.config.get("routes") or {}).get(task_type, []):
            try:
                pname, provider, model_id, model = self._model(ref)
            except NoRoute as exc:
                errors.append(str(exc))
                continue
            if needs_vision and not model.get("supports_vision"):
                continue
            if not self.model_available(ref):
                continue
            if provider.get("type") == "local":
                text = local_handler(messages) if local_handler else None
                result = {
                    "provider": pname, "model": model_id, "text": text,
                    "local": True, "usage": {"prompt_tokens": estimate_tokens(
                        json.dumps(messages, ensure_ascii=False)),
                        "completion_tokens": estimate_tokens(text or "")},
                    "cost_usd": 0.0, "cached": False, "fallback": bool(errors),
                }
                self.store.record_model_call(workflow_id, task_id, task_type, pname, model_id,
                                             result["usage"]["prompt_tokens"],
                                             result["usage"]["completion_tokens"], 0.0, False, 0)
                return result

            cache_key = hashlib.sha256(json.dumps(
                {"ref": ref, "messages": messages, "images": images or [], "json": json_mode},
                ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            if use_cache:
                hit = self.store.get_cached_model(cache_key)
                if hit:
                    self.store.record_model_call(workflow_id, task_id, task_type, pname, model_id,
                                                 hit.get("usage", {}).get("prompt_tokens", 0),
                                                 hit.get("usage", {}).get("completion_tokens", 0),
                                                 hit.get("cost_usd", 0.0), True, 0)
                    return {**hit, "cached": True}

            spent = self.store.model_stats(workflow_id)["cost_usd"] if workflow_id else 0.0
            estimate_in = estimate_tokens(json.dumps(messages, ensure_ascii=False))
            estimate_out = max_tokens
            estimate = self.cost_usd(model, estimate_in, estimate_out)
            if spent + estimate > self._budget(workflow_id):
                errors.append(f"{ref}: budget would be exceeded (spent={spent:.4f}, "
                              f"estimate={estimate:.4f}, budget={self._budget(workflow_id):.4f})")
                continue
            try:
                result = self._call_openai(provider, model_id, model, messages, images,
                                           json_mode, max_tokens)
            except Exception as exc:
                errors.append(f"{ref}: {type(exc).__name__}: {str(exc)[:220]}")
                continue
            result.update({"provider": pname, "model": model_id, "fallback": bool(errors),
                           "cached": False})
            if use_cache:
                self.store.put_cached_model(cache_key, pname, model_id, result)
            self.store.record_model_call(workflow_id, task_id, task_type, pname, model_id,
                                         result["usage"]["prompt_tokens"],
                                         result["usage"]["completion_tokens"],
                                         result["cost_usd"], False,
                                         int(result.pop("_latency_ms", 0)))
            return result
        if needs_vision:
            raise NoVisionProvider("no configured vision model could accept the request: " + "; ".join(errors))
        raise ModelUnavailable("no model route succeeded: " + "; ".join(errors))

    def _call_openai(self, provider: dict, model_id: str, model: dict,
                     messages: list[dict], images: list[str] | None,
                     json_mode: bool, max_tokens: int) -> dict:
        key = self._api_key(provider)
        base = self._base_url(provider)
        if not key or not base:
            raise ModelUnavailable("api key/base url missing")
        content = messages
        if images:
            if not model.get("supports_vision"):
                raise NoVisionProvider(f"{model_id} does not support vision")
            last = dict(messages[-1])
            parts = [{"type": "text", "text": last.get("content", "")}]
            for image in images:
                if not Path(image).exists():
                    raise FileNotFoundError(f"image not found: {image}")
                import base64
                b64 = base64.b64encode(Path(image).read_bytes()).decode("ascii")
                parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
            last["content"] = parts
            content = messages[:-1] + [last]
        payload: dict[str, Any] = {
            "model": model_id, "messages": content, "temperature": 0.2,
            "max_tokens": max_tokens, "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        req = urllib.request.Request(
            base.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            method="POST",
        )
        started = time.time()
        with urllib.request.urlopen(
                req, timeout=float(provider.get("timeout_sec", 120))) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["choices"][0]["message"].get("content") or ""
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or estimate_tokens(json.dumps(content, ensure_ascii=False)))
        completion_tokens = int(usage.get("completion_tokens") or estimate_tokens(text))
        return {
            "text": text,
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
            "cost_usd": self.cost_usd(model, prompt_tokens, completion_tokens),
            "raw_model": data.get("model", model_id),
            "_latency_ms": int((time.time() - started) * 1000),
        }

    def stats(self, workflow_id: str | None = None) -> dict:
        return self.store.model_stats(workflow_id)
