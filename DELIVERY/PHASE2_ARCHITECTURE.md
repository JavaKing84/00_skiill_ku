# Phase 2 架构（Agent Runtime）

## 1. 分层

```
入口      CLI (ksk) · MCP (15 tools) · Web/API 控制台 (ksk serve)
编排      Orchestrator / Planner / WorkflowRunner（既有 DAG）
Agent     CodingAgent：Plan → Act → Observe → Evaluate → Replan
工具      Toolbox：search/read/structure/edit/write/delete/git/run_tests/analyze/progress
执行      CapabilityExecutor（内置/插件）· Sandbox（bwrap/subprocess）
状态      SQLite：workflows/tasks/events + agent_runs/agent_steps/agent_events
横切      licensing（素材授权）· router（模型）· console token
```

## 2. Agent 与工作流的关系

- 工作流 DAG 负责“领域流水线”（视频 11 步等）；
- CodingAgent 是独立的任务内核，用同一 SQLite 文件但独立表；
- 两者共享工具、模型路由、日志与状态风格，但 Agent 不强行塞进 DAG 模板，
  避免把“改代码”硬编码成固定 9 步。

## 3. Agent 状态机

```
QUEUED → PLANNING → RUNNING → SUCCEEDED / PARTIAL_SUCCESS / FAILED
                        ├→ WAITING_APPROVAL →（approve）→ RUNNING
                        ├→ CANCELLED（协作式，动作边界）
                        └→ TIMED_OUT（deadline）
```

- 转移合法性由 `AgentStore.transition` 强制（非法转移抛错）。
- 每次转移、每一步动作都有事件/步骤记录。
- 观察结果（最后结果、测试是否通过、失败分析）持久化，支持 `resume`。
- 编辑工具幂等：重复应用同一补丁返回 `already_applied`，避免恢复时重复副作用。

## 4. 插件执行路径

```
CapabilityExecutor.execute
  ├─ 内置能力（plugin_id 为空）→ 进程内调用
  └─ 插件能力（plugin_id 非空）→ isolation=bwrap 默认
         → bwrap: 只读项目根、仅工作区可写、默认无网络、PID/IPC/UTS 隔离
         → 无 bwrap 时降级 subprocess，并明确记录 runtime
```

## 5. 安全边界

| 边界 | 实现 | 是否强制 |
|---|---|---|
| 文件写入 | bwrap 只 bind 工作区为 rw | 是 |
| 文件读取 | 只 ro-bind 项目根与系统目录；宿主 home 不可见 | 是 |
| 网络 | 无 `network` 权限时 `--unshare-net` | 是 |
| 超时 | 父进程 timeout + kill | 是 |
| 内存/进程数 | 子进程 RLIMIT_AS/RLIMIT_NPROC | 是 |
| 外部命令 | 未过滤 | **否，明确记录** |
| 多租户 | 同 UID，不是多租户沙箱 | **否** |

## 6. 视频语义

```
媒体事实（ffmpeg/numpy） → 规则标签
语义观察（仅视觉模型）   → provenance=vision_model / UNOBSERVED / ERROR
叙事推断（导演规则）     → 镜头职责、情绪曲线
剪辑决策（selector）     → 评分 + 语义命中加分（仅 OBSERVED）
```

无视觉模型时，所有语义字段为 `UNOBSERVED`，不把统计结果改名为“理解”。

## 7. 控制台

- 只读页面 + `/api/workflows`、`/api/agents`；
- 管理接口（创建/取消/批准）需要 `KSK_CONSOLE_TOKEN`；
- `project_root` 必须在允许根目录内；
- 取消是协作式：任务在动作边界停止，接口返回真实状态。
