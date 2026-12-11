# Web 控制台

## 1. 启动

```bash
export KSK_CONSOLE_TOKEN=<strong-random-token>   # 管理接口必需
ksk serve --host 127.0.0.1 --port 8787
# 或只读模式：不设置 token，管理接口一律 401
```

浏览器打开 `http://127.0.0.1:8787/`。页面每 5 秒刷新，展示：

- 工作流：状态、任务、失败节点、BLOCKED 原因；
- Agent 任务：状态、步数、每步工具与错误类型；
- 运行时：bwrap 是否可用、权限强制范围。

## 2. API

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/workflows` | 否 | 工作流快照 |
| GET | `/api/workflows/<id>/events` | 否 | 事件流 |
| GET | `/api/agents` | 否 | run 列表 + 运行时健康 |
| GET | `/api/agents/<id>` | 否 | 步骤 + 事件 |
| POST | `/api/agents` | Token | 创建 Agent run |
| POST | `/api/agents/<id>/cancel` | Token | 协作式取消 |
| POST | `/api/agents/<id>/approve` | Token + `{"confirm": true}` | 批准危险动作 |

鉴权头：`X-KSK-Token`（或 `?token=`，仅便于 curl）。

## 3. 安全

- `project_root` 必须位于允许根目录（默认仓库根，可由 `allowed_roots` 注入）；
  越界返回 403。
- 创建任务时可选 `scripted_actions` **仅在 `allow_scripted=True`（演示/测试）** 时启用；
  生产模式应配置真实模型。
- 危险工具仍走审批；批准必须显式 `confirm`。
- 页面与 API 不返回任何 API Key；Token 不出现在 HTML。
- 取消是协作式：在动作边界停止；接口返回真实状态，不谎称已强杀。

## 4. 测试

`tests/test_ksk_console.py`（16 项）：

- 无 Token 创建 → 401；越界 root → 403；
- 创建并轮询到 SUCCEEDED，文件真实被修改；
- 慢任务取消 → CANCELLED；
- 危险动作 → WAITING_APPROVAL；无 confirm → 400；confirm 后执行并完成；
- `/api/agents` 列表与运行时健康；HTML 不含 Token。
