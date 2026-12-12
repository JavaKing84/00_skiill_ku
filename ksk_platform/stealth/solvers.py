"""打码层：官方 API 求解 + 本地点击 + 人工接管。

三个原则：
1. **只走官方 API**，不模拟控制台、不共享账号；key 只从环境变量读，绝不写进仓库或账本。
2. **失败必须可行动**：没 key 就抛 ``SolverUnavailable`` 并给出"配哪个变量 / 买哪个套餐"，
   不返回 None 让上层猜。
3. **成本可见**：每次求解返回估算费用，账本累计，避免"跑通了但烧了钱"。

价格是 2026-12 官方页标注的量级（2Captcha/CapSolver ≈ $2–3 / 1000 次），
仅用于预算提示，真实计费以各自账户为准。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .challenge import Challenge


class SolverError(RuntimeError):
    """求解失败（API 报错、超时、题面不支持）。"""


class SolverUnavailable(RuntimeError):
    """没有可用的求解后端（缺 key / 缺浏览器）。带 unblock 结构。"""

    def __init__(self, message: str, unblock: dict | None = None):
        super().__init__(message)
        self.unblock = unblock or {}


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    env: str
    families: tuple[str, ...]
    unit_usd: float
    docs: str
    note: str = ""

    def to_dict(self, configured: bool) -> dict:
        return {"id": self.id, "label": self.label, "env": self.env,
                "families": list(self.families), "unit_usd": self.unit_usd,
                "docs": self.docs, "note": self.note, "configured": configured}


PROVIDERS: tuple[Provider, ...] = (
    Provider("twocaptcha", "2Captcha", "TWOCAPTCHA_API_KEY",
             ("recaptcha", "hcaptcha", "turnstile", "arkose", "geetest"), 0.0030,
             "https://2captcha.com/api-docs",
             "老牌，题面最全；getTaskResult 轮询，平均 10–40s"),
    Provider("capsolver", "CapSolver", "CAPSOLVER_API_KEY",
             ("recaptcha", "hcaptcha", "turnstile", "arkose"), 0.0020,
             "https://docs.capsolver.com/",
             "单价低、Turnstile 成功率稳定；task 类型显式声明"),
    Provider("nopecha", "NopeCHA", "NOPECHA_API_KEY",
             ("recaptcha", "hcaptcha", "turnstile", "arkose"), 0.0030,
             "https://nopecha.com/api-reference/",
             "与同名浏览器扩展同源，扩展用户可直接复用额度"),
)

_BY_ID = {p.id: p for p in PROVIDERS}

# kind -> 各 provider 的题面类型
_2CAPTCHA_METHOD = {
    "recaptcha_v2": "userrecaptcha",
    "recaptcha_v3": "userrecaptcha",
    "hcaptcha": "hcaptcha",
    "turnstile": "turnstile",
    "arkose": "funcaptcha",
    "geetest": "geetest",
}
_CAPSOLVER_TYPE = {
    "recaptcha_v2": "ReCaptchaV2TaskProxyLess",
    "recaptcha_v3": "ReCaptchaV3TaskProxyLess",
    "hcaptcha": "HCaptchaTaskProxyLess",
    "turnstile": "AntiTurnstileTaskProxyLess",
    "arkose": "FunCaptchaTaskProxyLess",
}
_NOPECHA_TYPE = {
    "recaptcha_v2": "recaptcha2",
    "recaptcha_v3": "recaptcha3",
    "hcaptcha": "hcaptcha",
    "turnstile": "turnstile",
    "arkose": "funcaptcha",
}


def api_key(provider: str, override: str | None = None) -> str:
    if override:
        return override.strip()
    spec = _BY_ID.get(provider)
    return (os.environ.get(spec.env, "") if spec else "").strip()


def available_solvers() -> list[dict]:
    rows = [p.to_dict(bool(api_key(p.id))) for p in PROVIDERS]
    rows.append({"id": "click", "label": "本地点击（Turnstile 复选框）", "env": "",
                 "families": ["turnstile"], "unit_usd": 0.0,
                 "docs": "内置", "note": "免费；需要 headed 或非无头环境，成功率取决于站点",
                 "configured": True})
    rows.append({"id": "human", "label": "人工接管", "env": "",
                 "families": ["*"], "unit_usd": 0.0,
                 "docs": "内置", "note": "打印提示并等待真人在浏览器里完成，超时即 BLOCKED",
                 "configured": True})
    return rows


def providers_for(challenge: Challenge) -> list[Provider]:
    """按"能否处理该题面 + 单价 + 顺序"给候选 provider。"""
    if not challenge.supported:
        return []
    family = challenge.family
    return [p for p in PROVIDERS if family in p.families]


def _http_json(url: str, payload: dict | None = None, *, timeout: float = 30) -> dict:
    data = None
    headers = {"Accept": "application/json", "User-Agent": "ksk-stealth/1.0"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:  # 4xx/5xx 也要把 body 读出来
        raise SolverError(f"HTTP {exc.code} from {urllib.parse.urlsplit(url).netloc}: "
                          f"{exc.read()[:200]!r}") from exc
    except Exception as exc:  # noqa: BLE001
        raise SolverError(f"{type(exc).__name__}: {exc}") from exc
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        raise SolverError(f"non-JSON response: {body[:200]!r}") from exc
    if not isinstance(parsed, dict):
        raise SolverError(f"unexpected response type: {type(parsed).__name__}")
    return parsed


def _poll(fn, *, deadline: float, interval: float = 4.0) -> str:
    last = ""
    while time.time() < deadline:
        token, last = fn()
        if token:
            return token
        time.sleep(interval)
    raise SolverError(f"timeout waiting for token（last={last or 'pending'}）")


# ------------------------------------------------------------------ providers
def _solve_2captcha(challenge: Challenge, key: str, timeout_s: float) -> str:
    method = _2CAPTCHA_METHOD.get(challenge.kind)
    if not method:
        raise SolverError(f"2Captcha 不支持 {challenge.kind}")
    form: dict[str, str] = {"key": key, "method": method, "pageurl": challenge.url,
                            "json": "1"}
    if challenge.kind in ("recaptcha_v2", "recaptcha_v3"):
        form["googlekey"] = challenge.sitekey
        if challenge.kind == "recaptcha_v3":
            form.update({"version": "v3", "action": "verify", "min_score": "0.7"})
    elif challenge.kind == "arkose":
        form["publickey"] = challenge.sitekey
    elif challenge.kind == "geetest":
        form["gt"] = challenge.sitekey
        form["challenge"] = challenge.sitekey
    else:
        form["sitekey"] = challenge.sitekey
    if not challenge.sitekey and challenge.kind != "turnstile":
        raise SolverError("missing sitekey：页面里没抽到 sitekey，先人工确认再提交")

    url = "https://2captcha.com/in.php?" + urllib.parse.urlencode(form)
    created = _http_json(url, timeout=30)
    if str(created.get("status")) != "1":
        raise SolverError(f"2Captcha in.php: {created.get('request')}")
    task_id = str(created.get("request"))

    def once():
        payload = _http_json("https://2captcha.com/res.php?" + urllib.parse.urlencode(
            {"key": key, "action": "get", "id": task_id, "json": "1"}), timeout=30)
        status = str(payload.get("status"))
        request_value = str(payload.get("request") or "")
        if status == "1":
            return request_value, "ready"
        if request_value.startswith("ERROR"):
            raise SolverError(f"2Captcha res.php: {request_value}")
        return "", request_value or "CAPCHA_NOT_READY"

    return _poll(once, deadline=time.time() + timeout_s)


def _solve_capsolver(challenge: Challenge, key: str, timeout_s: float) -> str:
    task_type = _CAPSOLVER_TYPE.get(challenge.kind)
    if not task_type:
        raise SolverError(f"CapSolver 不支持 {challenge.kind}（需要额外的 gt/challenge 参数）")
    task: dict = {"type": task_type, "websiteURL": challenge.url}
    if challenge.kind == "arkose":
        task["websitePublicKey"] = challenge.sitekey
    else:
        task["websiteKey"] = challenge.sitekey
    if challenge.kind == "recaptcha_v3":
        task["pageAction"] = "verify"
    created = _http_json("https://api.capsolver.com/createTask",
                         {"clientKey": key, "task": task}, timeout=30)
    if created.get("errorId"):
        raise SolverError(f"CapSolver createTask: {created.get('errorCode')} "
                          f"{created.get('errorDescription')}")
    task_id = created.get("taskId")
    if not task_id:
        raise SolverError(f"CapSolver createTask: no taskId {created}")

    def once():
        payload = _http_json("https://api.capsolver.com/getTaskResult",
                             {"clientKey": key, "taskId": task_id}, timeout=30)
        if payload.get("errorId"):
            raise SolverError(f"CapSolver getTaskResult: {payload.get('errorCode')} "
                              f"{payload.get('errorDescription')}")
        if payload.get("status") == "ready":
            solution = payload.get("solution") or {}
            for field_name in ("gRecaptchaResponse", "token", "text"):
                if solution.get(field_name):
                    return str(solution[field_name]), "ready"
            raise SolverError(f"CapSolver solution without token: {solution}")
        return "", str(payload.get("status") or "processing")

    return _poll(once, deadline=time.time() + timeout_s)


def _solve_nopecha(challenge: Challenge, key: str, timeout_s: float) -> str:
    type_name = _NOPECHA_TYPE.get(challenge.kind)
    if not type_name:
        raise SolverError(f"NopeCHA 不支持 {challenge.kind}")
    created = _http_json("https://api.nopecha.com/token",
                         {"key": key, "type": type_name,
                          "sitekey": challenge.sitekey, "url": challenge.url}, timeout=30)
    if created.get("error"):
        raise SolverError(f"NopeCHA submit: error {created['error']}")
    job = created.get("data")
    if not job:
        raise SolverError(f"NopeCHA submit: no job id {created}")

    def once():
        payload = _http_json("https://api.nopecha.com/token?" + urllib.parse.urlencode(
            {"key": key, "id": job}), timeout=30)
        if payload.get("error"):
            raise SolverError(f"NopeCHA poll: error {payload['error']}")
        token = payload.get("data")
        return (str(token), "ready") if isinstance(token, str) and len(token) > 20 else ("", "pending")

    return _poll(once, deadline=time.time() + timeout_s)


_SOLVERS = {"twocaptcha": _solve_2captcha, "capsolver": _solve_capsolver,
            "nopecha": _solve_nopecha}


def pick_provider(challenge: Challenge, prefer: str = "auto",
                  override_key: str | None = None) -> str:
    """选一个"已配置且能解这道题"的 provider；没有就抛 SolverUnavailable。"""
    prefer = (prefer or "auto").strip().lower()
    candidates = providers_for(challenge)
    if not candidates:
        raise SolverUnavailable(
            f"{challenge.label} 没有对应打码 API 题面",
            {"kind": "manual", "reason": f"{challenge.kind} 属指纹/视觉类挑战",
             "steps": ["换 CloakBrowser 内核重试（指纹一致才可能自动过）",
                       "或 human 模式下人工完成"]})
    if prefer not in ("auto", ""):
        if prefer in ("click", "human"):
            return prefer
        spec = _BY_ID.get(prefer)
        if spec is None:
            raise SolverUnavailable(f"未知求解器 {prefer}")
        if not api_key(prefer, override_key):
            raise SolverUnavailable(
                f"{spec.label} 未配置 key",
                {"kind": "credential", "env": spec.env, "docs": spec.docs,
                 "steps": [f"export {spec.env}=<your key>",
                           f"或 ksk config 写入 .env（见 docs/{spec.id} 文档）"]})
        if challenge.family not in spec.families:
            raise SolverUnavailable(
                f"{spec.label} 不支持 {challenge.kind}",
                {"kind": "capability", "supported": list(spec.families)})
        return prefer

    configured = [p for p in candidates if api_key(p.id, override_key)]
    if not configured:
        raise SolverUnavailable(
            f"识别到 {challenge.label}，但没有任何打码后端 key",
            {"kind": "credential",
             "env": [p.env for p in candidates],
             "docs": candidates[0].docs,
             "steps": [f"export {candidates[0].env}=<your key>  # 单价约 "
                       f"${candidates[0].unit_usd}/次",
                       "或改用 solver=click（Turnstile 复选框）/ solver=human（人工接管）"]})
    configured.sort(key=lambda p: p.unit_usd)
    return configured[0].id


def solve_challenge(challenge: Challenge, *, provider: str = "auto",
                    api_key_override: str | None = None,
                    timeout_s: float = 180.0) -> dict:
    """返回 {provider, token, cost_usd, elapsed_ms}；失败抛 SolverError/SolverUnavailable。"""
    chosen = pick_provider(challenge, provider, api_key_override)
    if chosen in ("click", "human"):
        return {"provider": chosen, "token": "", "cost_usd": 0.0, "elapsed_ms": 0,
                "kind": challenge.kind, "note": "本地动作，由 runner 执行"}
    started = time.time()
    token = _SOLVERS[chosen](challenge, api_key(chosen, api_key_override), timeout_s)
    spec = _BY_ID[chosen]
    return {"provider": chosen, "token": token, "cost_usd": spec.unit_usd,
            "elapsed_ms": int((time.time() - started) * 1000),
            "kind": challenge.kind, "family": challenge.family}


# -------------------------------------------------------------------- inject
_RESPONSE_FIELD = {
    "turnstile": "cf-turnstile-response",
    "cloudflare_challenge": "cf-turnstile-response",
    "recaptcha_v2": "g-recaptcha-response",
    "recaptcha_v3": "g-recaptcha-response",
    "hcaptcha": "h-captcha-response",
}


def inject_token_js(challenge: Challenge, token: str) -> str:
    """把 token 写进页面并触发回调。返回一段可直接 evaluate 的 JS。"""
    field_name = _RESPONSE_FIELD.get(challenge.kind, "g-recaptcha-response")
    payload = json.dumps(token)
    field = json.dumps(field_name)
    return f"""
(() => {{
  const token = {payload};
  const fieldName = {field};
  const setNative = (el, value) => {{
    const proto = el instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(el, value);
    el.dispatchEvent(new Event('input', {{bubbles: true}}));
    el.dispatchEvent(new Event('change', {{bubbles: true}}));
  }};
  let found = 0;
  document.querySelectorAll(`textarea[name="${{fieldName}}"], input[name="${{fieldName}}"]`)
    .forEach(el => {{ try {{ setNative(el, token); found++; }} catch (e) {{}} }});
  if (!found) {{
    document.querySelectorAll('textarea[id*="captcha"], textarea[class*="captcha"]')
      .forEach(el => {{ try {{ setNative(el, token); found++; }} catch (e) {{}} }});
  }}
  window.__kskToken = token;
  const out = {{written: found, field: fieldName}};
  try {{
    const cfg = window.___grecaptcha_cfg;
    if (cfg && cfg.clients) {{
      Object.values(cfg.clients).forEach(client => {{
        Object.values(client).forEach(v => {{
          if (v && typeof v.callback === 'function') {{ v.callback(token); out.callback = true; }}
        }});
      }});
    }}
  }} catch (e) {{ out.callbackError = String(e).slice(0, 80); }}
  try {{
    if (window.turnstile && typeof window.turnstile.getResponse === 'function') {{
      out.turnstilePresent = true;
    }}
    if (typeof window.__cfTurnstileCallback === 'function') {{
      window.__cfTurnstileCallback(token); out.cfCallback = true;
    }}
  }} catch (e) {{}}
  return out;
}})()
"""
