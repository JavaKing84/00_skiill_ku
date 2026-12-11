# Coding Agent Runtime

## 1. 模块

| 文件 | 职责 |
|---|---|
| `ksk_platform/agent/state.py` | run/step/event 持久化、状态机、取消标志、预算/deadline |
| `ksk_platform/agent/tools.py` | 有界工具：schema 校验、路径 jail、权限、超时、结构化错误 |
| `ksk_platform/agent/runtime.py` | 循环、审批、取消、超时、恢复、失败判定 |
| `tests/test_ksk_agent_{tools,runtime,control}.py` | 真实文件/真实测试的端到端与故障路径 |

## 2. 工具清单

| 工具 | 权限 | 说明 |
|---|---|---|
| `search` | read | 按文件名/内容搜索 |
| `read` | read | 带行号读取 |
| `structure` | read | 目录结构 |
| `edit` | write | 精确替换，幂等（已替换则 no-op） |
| `write_file` | write | 创建/覆盖（回归测试） |
| `delete_path` | write + **approval** | 危险操作，必须批准 |
| `git_status` / `git_diff` | git | 只读 |
| `run_tests` | exec | 固定 `python -m unittest/pytest`，不接受 shell 字符串 |
| `analyze_failure` | read | 解析失败测试、文件/行号、异常类型 |
| `task_progress` | read | 预算/进度回调 |

所有路径经 `resolve()` 后必须位于项目根内；`.git` 与 `.env` 等敏感文件直接拒绝。

## 3. 循环

```
plan（模型或脚本）
loop（受 max_actions 限制）:
  取消检查 → TIMED_OUT 检查
  取动作 → finish? → 审批工具? → 执行 → 记录 step → 更新 observation
  run_tests 后记录 tests_passed + failure_analysis
```

- `finish SUCCEEDED` 在最近一次测试失败时会被拒绝（FAILED），防止“谎称成功”。
- 无可执行模型时直接 `FAILED`，错误写明 `no model configured`。
- 未实现 LLM 时使用 `ScriptedModel` 测试替身；报告与文档明确标注“脚本模型”，
  不宣传为真实大模型自主开发。

## 4. 状态与恢复

- 表：`agent_runs` / `agent_steps` / `agent_events`（与 workflows 同库不同表）。
- 事件：`run.created`、`run.state`、`step.recorded`、`run.cancel_requested`。
- 恢复：进程中断后 `resume(run_id)` 从 RUNNING 继续；observation 已持久化。
- 幂等：编辑重复执行不产生二次副作用；删除已不存在的文件返回 `already_absent`。

## 5. 审批与取消

- 危险工具（删除）暂停为 `WAITING_APPROVAL`，记录 pending action；批准后继续。
- 取消：设置 DB 标志，循环在动作边界停止；调用方通过取消接口/CLI 返回真实状态。
- **限制**：正在执行的单个工具调用不会被强杀（本轮未给工具加进程组终止），
  文档与接口不宣称“即时强杀”。

## 6. 验证证据

- `test_ksk_agent_tools`：25 项（schema/越权/幂等/测试/git/审批）。
- `test_ksk_agent_runtime`：真实临时项目修 Bug；包含“第一次故意改错 → 测试失败 →
  再修正 → 通过”的迭代；另有“谎称成功被拒”“无模型失败”“断点恢复”。
- `test_ksk_agent_control`：审批、协作取消、超时、PARTIAL_SUCCESS、非法状态转移。
