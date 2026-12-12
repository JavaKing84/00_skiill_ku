"""飞书（Lark）通用适配器：不依赖任何客户端插件，凭据通过环境变量注入。

定位
----
C11 原本登记的是"Trae lark 插件（22 skills）"——那是别人客户端里的东西。
本模块只做**边界清晰的那部分**：用飞书开放平台的公开 HTTP 契约，把
``tenant_access_token`` 换取、消息发送、文档/表格创建包装成可注入 transport
的适配器。

三条硬约束
----------
1. **不伪造授权**：没有 ``LARK_APP_ID`` / ``LARK_APP_SECRET`` 时，
   ``auth_status()`` 明确返回 ``missing``，任何调用抛 ``LarkAuthRequired``，
   绝不返回假成功。
2. **可离线测试**：``transport`` 可注入，测试用 ``MockTransport`` 断言请求形状，
   不需要真实租户。
3. **企业租户边界**：需要管理员授权的能力（如给他人发消息、访问共享文档）
   在文档与错误码里写清楚，不在代码里假装能做。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import quote

import requests

DEFAULT_BASE = "https://open.feishu.cn"


class LarkError(RuntimeError):
    def __init__(self, message: str, *, code: int | None = None, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status


class LarkAuthRequired(LarkError):
    """缺少 app_id/app_secret，或令牌被拒。"""


class LarkPermissionDenied(LarkError):
    """令牌有效但无权访问该资源（企业租户权限 / 应用未开通权限）。"""


class LarkRateLimited(LarkError):
    """429：需要退避重试。"""


@dataclass
class LarkResponse:
    status: int
    payload: dict[str, Any] = field(default_factory=dict)
    text: str = ""

    @property
    def code(self) -> int:
        try:
            return int(self.payload.get("code", 0))
        except (TypeError, ValueError):
            return 0

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.code == 0


# ------------------------------------------------------------------ transport
Transport = Callable[..., LarkResponse]


@dataclass
class HttpTransport:
    """默认 transport：真实发 HTTP，带超时与 UA。"""

    timeout: float = 20.0

    def __call__(self, method: str, url: str, *, headers: dict[str, str] | None = None,
                 json_body: dict[str, Any] | None = None) -> LarkResponse:
        try:
            resp = requests.request(method, url, headers=headers or {}, json=json_body,
                                    timeout=self.timeout)
        except requests.RequestException as exc:
            raise LarkError(f"{method} {url}: {type(exc).__name__}: {exc}") from exc
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        return LarkResponse(status=resp.status_code, payload=payload, text=resp.text[:400])


class MockTransport:
    """测试用：按 (method, path 片段) 返回预置响应，并记录所有请求。"""

    def __init__(self, routes: dict[str, LarkResponse | tuple[int, dict]] | None = None):
        self.routes = routes or {}
        self.calls: list[dict[str, Any]] = []

    def __call__(self, method: str, url: str, *, headers: dict[str, str] | None = None,
                 json_body: dict[str, Any] | None = None) -> LarkResponse:
        self.calls.append({"method": method, "url": url, "headers": headers or {}, "json": json_body})
        for key, value in self.routes.items():
            if key in url:
                if isinstance(value, tuple):
                    status, payload = value
                    return LarkResponse(status=status, payload=payload)
                return value
        return LarkResponse(status=404, payload={"code": 404, "msg": "no mock route"})


# ------------------------------------------------------------------ 适配器
DEFAULT_TOKEN_TTL = 7000  # 飞书 tenant_access_token 有效期约 2 小时，留余量


class LarkAdapter:
    """飞书开放平台最小适配器：换 token、发消息、建文档。

    Parameters
    ----------
    app_id / app_secret : 不给则从 ``LARK_APP_ID`` / ``LARK_APP_SECRET`` 读；
                          都没有时 ``auth_status()`` 报 ``missing``。
    transport           : 可注入（测试用 ``MockTransport``）。
    """

    def __init__(self, app_id: str | None = None, app_secret: str | None = None,
                 *, base_url: str | None = None, transport: Transport | None = None,
                 token_ttl: int = DEFAULT_TOKEN_TTL):
        self.app_id = (app_id or os.environ.get("LARK_APP_ID") or "").strip()
        self.app_secret = (app_secret or os.environ.get("LARK_APP_SECRET") or "").strip()
        self.base_url = (base_url or os.environ.get("LARK_BASE_URL") or DEFAULT_BASE).rstrip("/")
        self.transport: Transport = transport or HttpTransport()
        self.token_ttl = token_ttl
        self._token: str | None = None
        self._token_at: float = 0.0

    # ---------------------------------------------------------------- 状态
    def auth_status(self) -> dict[str, Any]:
        configured = bool(self.app_id and self.app_secret)
        return {
            "configured": configured,
            "app_id_present": bool(self.app_id),
            "app_secret_present": bool(self.app_secret),
            "state": "ready" if configured else "missing",
            "token_cached": bool(self._token) and (time.time() - self._token_at) < self.token_ttl,
            "base_url": self.base_url,
            "unblock": None if configured else {
                "kind": "credential",
                "needs": ["LARK_APP_ID", "LARK_APP_SECRET"],
                "steps": [
                    "在飞书开放平台创建企业自建应用，拿到 App ID / App Secret",
                    "把两者写进仓库根 .env（已被 .gitignore 排除）",
                    "在应用后台开通所需权限：im:message send、docx:document、sheets:spreadsheet",
                    "企业管理员审核通过后 tenant_access_token 才可用",
                ],
                "verified_without": "未配置时 auth_status=missing，发送/建文档抛 LarkAuthRequired，绝不伪造成功",
            },
        }

    # ---------------------------------------------------------------- token
    def _require_config(self) -> None:
        if not (self.app_id and self.app_secret):
            raise LarkAuthRequired(
                "缺少 LARK_APP_ID / LARK_APP_SECRET；"
                "见 LarkAdapter.auth_status()['unblock'] 的配置步骤")

    def tenant_token(self, *, force: bool = False) -> str:
        """取 tenant_access_token（带缓存）。被拒时按状态码分类抛错。"""
        self._require_config()
        if not force and self._token and (time.time() - self._token_at) < self.token_ttl:
            return self._token
        response = self.transport(
            "POST", f"{self.base_url}/open-apis/auth/v3/tenant_access_token/internal",
            headers={"Content-Type": "application/json; charset=utf-8"},
            json_body={"app_id": self.app_id, "app_secret": self.app_secret})
        if response.status in (401, 403):
            raise LarkAuthRequired(f"企业凭据被拒（HTTP {response.status}）"
                                   f"：{response.payload.get('msg') or response.text}",
                                   code=response.code, status=response.status)
        if response.status == 429:
            raise LarkRateLimited("换取 token 被限流（HTTP 429）", status=429)
        token = str(response.payload.get("tenant_access_token") or "")
        if not response.ok or not token:
            raise LarkError(f"换 token 失败：code={response.code} "
                            f"msg={response.payload.get('msg') or response.text}",
                            code=response.code, status=response.status)
        self._token = token
        self._token_at = time.time()
        return token

    def _call(self, method: str, path: str, *, params: dict[str, str] | None = None,
              json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        token = self.tenant_token()
        url = f"{self.base_url}{path}"
        if params:
            url += "?" + "&".join(f"{k}={quote(str(v))}" for k, v in params.items())
        response = self.transport(method, url,
                                  headers={"Authorization": f"Bearer {token}",
                                           "Content-Type": "application/json; charset=utf-8"},
                                  json_body=json_body)
        if response.status in (401, 403):
            raise LarkPermissionDenied(
                f"无权访问 {path}（HTTP {response.status}）：应用未开通该权限或企业租户未授权；"
                f"{response.payload.get('msg') or response.text}",
                code=response.code, status=response.status)
        if response.status == 429:
            raise LarkRateLimited(f"{path} 被限流（HTTP 429）", status=429)
        if not response.ok:
            raise LarkError(f"{method} {path} 失败：code={response.code} "
                            f"msg={response.payload.get('msg') or response.text}",
                            code=response.code, status=response.status)
        return response.payload

    # ---------------------------------------------------------------- 能力
    @staticmethod
    def _validate_receive_id(receive_id: str, receive_id_type: str) -> None:
        if receive_id_type not in ("open_id", "user_id", "union_id", "email", "chat_id"):
            raise ValueError(f"receive_id_type 非法：{receive_id_type}")
        if not receive_id or len(receive_id) > 200:
            raise ValueError("receive_id 必须非空且不超过 200 字符")
        if receive_id_type == "email" and "@" not in receive_id:
            raise ValueError("receive_id_type=email 时 receive_id 必须是邮箱")
        if receive_id_type == "chat_id" and not receive_id.startswith("oc_"):
            raise ValueError("chat_id 通常以 oc_ 开头")

    def send_text(self, receive_id: str, text: str, *, receive_id_type: str = "chat_id") -> dict[str, Any]:
        """发一条纯文本消息。内容会按飞书要求包成 ``{"text": ...}``。"""
        self._validate_receive_id(receive_id, receive_id_type)
        if not str(text or "").strip():
            raise ValueError("text 不能为空")
        body = {"receive_id": receive_id, "msg_type": "text",
                "content": json.dumps({"text": str(text)}, ensure_ascii=False)}
        data = self._call("POST", "/open-apis/im/v1/messages",
                          params={"receive_id_type": receive_id_type}, json_body=body)
        return {"message_id": (data.get("data") or {}).get("message_id"),
                "chat_id": (data.get("data") or {}).get("chat_id"),
                "receive_id_type": receive_id_type}

    def create_document(self, title: str, *, folder_token: str | None = None) -> dict[str, Any]:
        if not str(title or "").strip():
            raise ValueError("title 不能为空")
        body: dict[str, Any] = {"title": title}
        if folder_token:
            body["folder_token"] = folder_token
        data = self._call("POST", "/open-apis/docx/v1/documents", json_body=body)
        doc = (data.get("data") or {}).get("document") or {}
        return {"document_id": doc.get("document_id"), "title": doc.get("title"),
                "revision": doc.get("revision_id")}

    def list_permissions(self, token: str | None = None) -> dict[str, Any]:
        """只读检查：当前 token 是否可用（不探测具体资源权限，避免误报）。"""
        if token:
            self._token = token
            self._token_at = time.time()
        probe = self.tenant_token()
        return {"token_present": bool(probe), "token_prefix": probe[:6] + "…",
                "ttl_cached": self.token_ttl,
                "note": "token 可用不代表某个具体资源已授权——权限按接口逐个校验"}


def adapter_from_env(**kwargs: Any) -> LarkAdapter:
    return LarkAdapter(**kwargs)
