#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C11 — 飞书通用适配器：无凭据行为、请求形状、错误分类、参数校验。

全部离线：``MockTransport`` 记录每一次请求，断言走的是飞书开放平台的公开契约
而不是某个客户端插件的私有行为。**从不**伪造租户授权成功。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.lark import (  # noqa: E402
    LarkAdapter,
    LarkAuthRequired,
    LarkError,
    LarkPermissionDenied,
    LarkRateLimited,
    LarkResponse,
    MockTransport,
)

CHECKS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        print(f"FAIL {name}: {detail}")
        sys.exit(1)
    CHECKS.append(name)
    print(f"PASS {name}")


TOKEN_OK = LarkResponse(status=200, payload={"code": 0, "tenant_access_token": "t-abc123",
                                             "expire": 7200})
MSG_OK = LarkResponse(status=200, payload={"code": 0, "data": {"message_id": "om_1", "chat_id": "oc_1"}})
DOC_OK = LarkResponse(status=200, payload={"code": 0, "data": {"document": {
    "document_id": "doxcn1", "title": "周报", "revision_id": 1}}})


def test_no_credentials() -> None:
    adapter = LarkAdapter(app_id="", app_secret="", transport=MockTransport())
    status = adapter.auth_status()
    check("C11 无凭据时 state=missing", status["state"] == "missing", json.dumps(status)[:120])
    check("C11 无凭据给出 unblock 指引", status["unblock"]["kind"] == "credential",
          json.dumps(status.get("unblock"), ensure_ascii=False)[:120])
    check("C11 unblock 说明不伪造", "绝不伪造" in status["unblock"]["verified_without"],
          status["unblock"]["verified_without"])
    for call, label in ((lambda: adapter.tenant_token(), "换 token"),
                        (lambda: adapter.send_text("oc_1", "hi"), "发消息"),
                        (lambda: adapter.create_document("t"), "建文档")):
        try:
            call()
        except LarkAuthRequired:
            check(f"C11 无凭据时{label}抛 LarkAuthRequired", True)
        else:
            check(f"C11 无凭据时{label}抛 LarkAuthRequired", False, "faked success")


def test_happy_path() -> None:
    transport = MockTransport({"tenant_access_token": TOKEN_OK,
                              "/im/v1/messages": MSG_OK,
                              "/docx/v1/documents": DOC_OK})
    adapter = LarkAdapter(app_id="cli_x", app_secret="secret", transport=transport)
    check("C11 有凭据时 state=ready", adapter.auth_status()["state"] == "ready")

    result = adapter.send_text("oc_abc", "早上好", receive_id_type="chat_id")
    check("C11 发消息返回 message_id", result["message_id"] == "om_1", str(result))
    call = transport.calls[-1]
    check("C11 发消息用 POST /open-apis/im/v1/messages",
          call["method"] == "POST" and "/open-apis/im/v1/messages" in call["url"], call["url"])
    check("C11 receive_id_type 进 query", "receive_id_type=chat_id" in call["url"], call["url"])
    check("C11 带 Bearer 令牌", call["headers"]["Authorization"] == "Bearer t-abc123",
          str(call["headers"]))
    body = call["json"]
    check("C11 文本消息 content 是 JSON 字符串",
          isinstance(body["content"], str) and json.loads(body["content"])["text"] == "早上好",
          str(body))
    check("C11 msg_type 为 text", body["msg_type"] == "text", str(body))

    doc = adapter.create_document("周报")
    check("C11 建文档返回 document_id", doc["document_id"] == "doxcn1", str(doc))
    check("C11 建文档请求带 title", transport.calls[-1]["json"]["title"] == "周报",
          str(transport.calls[-1]["json"]))

    token_calls_before = sum(1 for c in transport.calls if "tenant_access_token" in c["url"])
    adapter.send_text("oc_abc", "第二条")
    token_calls_after = sum(1 for c in transport.calls if "tenant_access_token" in c["url"])
    check("C11 令牌被缓存复用", token_calls_after == token_calls_before,
          f"{token_calls_before} -> {token_calls_after}")


def test_validation() -> None:
    adapter = LarkAdapter(app_id="cli_x", app_secret="s", transport=MockTransport({}))
    cases = [
        (lambda: adapter.send_text("", "hi"), "receive_id 为空"),
        (lambda: adapter.send_text("oc_1", "   "), "text 为空"),
        (lambda: adapter.send_text("x", "hi", receive_id_type="bogus"), "非法 receive_id_type"),
        (lambda: adapter.send_text("not-an-email", "hi", receive_id_type="email"), "email 缺 @"),
        (lambda: adapter.send_text("wrong-prefix", "hi", receive_id_type="chat_id"), "chat_id 前缀不对"),
        (lambda: adapter.create_document(""), "标题为空"),
    ]
    for call, label in cases:
        try:
            call()
        except ValueError:
            check(f"C11 参数校验拦截：{label}", True)
        except Exception as exc:  # noqa: BLE001
            check(f"C11 参数校验拦截：{label}", False, f"raised {type(exc).__name__}")
        else:
            check(f"C11 参数校验拦截：{label}", False, "accepted invalid input")


def test_error_classification() -> None:
    for status, payload, expected, label in (
        (401, {"code": 99991663, "msg": "invalid token"}, LarkAuthRequired, "401 认证失败"),
        # 换 token 阶段的 403 表示"应用被禁用/凭据被拒"，属于认证层；
        # 资源接口的 403 才是权限层（下面单独测）。
        (403, {"code": 99991672, "msg": "app disabled"}, LarkAuthRequired, "403 应用被拒"),
        (429, {"code": 99991400, "msg": "too many requests"}, LarkRateLimited, "429 限流"),
    ):
        bad_token = LarkResponse(status=status, payload=payload)
        transport = MockTransport({"tenant_access_token": bad_token})
        adapter = LarkAdapter(app_id="a", app_secret="b", transport=transport)
        try:
            adapter.tenant_token()
        except expected:
            check(f"C11 {label} 归类正确", True)
        except Exception as exc:  # noqa: BLE001
            check(f"C11 {label} 归类正确", False, f"got {type(exc).__name__}")
        else:
            check(f"C11 {label} 归类正确", False, "no error")

    # 令牌拿到了，但资源接口 403 → 权限错误而不是认证错误
    transport = MockTransport({"tenant_access_token": TOKEN_OK,
                              "/im/v1/messages": LarkResponse(status=403, payload={"code": 1, "msg": "denied"})})
    adapter = LarkAdapter(app_id="a", app_secret="b", transport=transport)
    try:
        adapter.send_text("oc_1", "hi")
    except LarkPermissionDenied as exc:
        check("C11 资源 403 报权限而非认证", "未开通" in str(exc) or "无权" in str(exc), str(exc))
    except Exception as exc:  # noqa: BLE001
        check("C11 资源 403 报权限而非认证", False, f"got {type(exc).__name__}")
    else:
        check("C11 资源 403 报权限而非认证", False, "no error")

    # 业务码非 0（HTTP 200）也必须失败
    transport = MockTransport({"tenant_access_token": LarkResponse(status=200, payload={"code": 10003, "msg": "bad"})})
    adapter = LarkAdapter(app_id="a", app_secret="b", transport=transport)
    try:
        adapter.tenant_token()
    except LarkError as exc:
        check("C11 HTTP 200 但业务码非 0 视为失败", "code=10003" in str(exc) or "换 token 失败" in str(exc),
              str(exc))
    else:
        check("C11 HTTP 200 但业务码非 0 视为失败", False, "treated as success")


def test_offline_no_network() -> None:
    """MockTransport 下不应产生任何真实网络调用。"""
    transport = MockTransport({"tenant_access_token": TOKEN_OK, "/im/v1/messages": MSG_OK})
    adapter = LarkAdapter(app_id="a", app_secret="b", transport=transport)
    adapter.send_text("oc_1", "x")
    check("C11 全部请求都经过注入的 transport", len(transport.calls) == 2, str(len(transport.calls)))
    check("C11 未回落到真实 HTTP", all("open.feishu.cn" in c["url"] for c in transport.calls),
          str([c["url"] for c in transport.calls]))


def test_env_injection(monkeypatch_env: dict) -> None:
    old = {k: os.environ.get(k) for k in monkeypatch_env}
    os.environ.update(monkeypatch_env)
    try:
        adapter = LarkAdapter(transport=MockTransport({}))
        check("C11 从环境变量读凭据", adapter.auth_status()["state"] == "ready",
              json.dumps(adapter.auth_status())[:120])
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main() -> int:
    test_no_credentials()
    test_happy_path()
    test_validation()
    test_error_classification()
    test_offline_no_network()
    test_env_injection({"LARK_APP_ID": "cli_env", "LARK_APP_SECRET": "env-secret"})
    print(f"\nPASS test_ksk_lark: {len(CHECKS)} checks "
          f"(no-cred/happy/validation/errors/offline/env)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
