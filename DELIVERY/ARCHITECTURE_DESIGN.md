# 架构设计（2.2）

## 1. 分层

```
入口层      CLI (ksk) / MCP stdio (15 tools) / 只读看板 (ksk serve)
编排层      Orchestrator → Planner → WorkflowRunner (DAG)
执行层      CapabilityExecutor（超时/重试/降级/审批/阻断）
能力层      21 runtime capabilities（video 12 + platform + plugin）
状态层      SQLite WAL: workflows/tasks/events/model_calls/model_cache/approvals
横切层      licensing（授权） / router（模型） / plugins（扩展） / webui
```

## 2. 组件职责

| 组件 | 文件 | 输入 | 输出 | 不负责 |
|---|---|---|---|---|
| Planner | `planner.py` | 目标、inputs、注册表 | 计划（任务/DAG/预算） | 执行、重试 |
| Orchestrator | `orchestrator.py` | 计划、执行动作 | 状态、产物索引 | 业务算法 |
| DAG Runner | `dag.py` | 计划、store、registry | 状态机推进 | 能力实现 |
| Executor | `executor.py` | 单个任务 + 上下文 | 输出/异常分类 | 依赖排序 |
| Registry | `registry.py` | YAML + 插件清单 | Capability 集合 | 执行 |
| Router | `router.py` | 任务类别 | 模型响应/统计 | 业务语义 |
| Licensing | `licensing.py` | 素材元数据 | 记录 + 用途判定 | 剪辑 |
| Publisher | `video/publish.py` | EDL + 台账 | 发布判定 | 删除工程 |

## 3. 状态机

```
PENDING → READY → RUNNING → SUCCEEDED
                    ├→ RETRYING → RUNNING
                    ├→ WAITING_APPROVAL → RUNNING
                    ├→ FAILED（必选任务）
                    ├→ SKIPPED（可选任务失败 / 上游失败且 optional）
                    └→ BLOCKED（素材缺口 / 上游失败）
PAUSED → RUNNING（resume）
CANCELLED（cancel）
工作流：任一 FAILED→FAILED；任一 BLOCKED→BLOCKED；含 SKIPPED→PARTIAL_SUCCESS；
        全部成功→SUCCEEDED；暂停→PAUSED。
```

要求中的 `PLANNING/WAITING/SUCCESS` 映射为：计划生成即返回（无持久 PLANNING 态），
`WAITING` 由 `PAUSED/WAITING_APPROVAL` 表达，`SUCCESS` 即 `SUCCEEDED`。

## 4. DAG 规则

1. `validate_plan`：唯一 task_id、依赖必须存在、无环、能力必须可执行。
2. 并行：同层 READY 任务按 `max_workers` 并发。
3. 失败传播：上游 FAILED/BLOCKED/CANCELLED → 下游必选 `BLOCKED`，可选 `SKIPPED`。
4. 部分成功：可选任务失败只影响自身，工作流降为 `PARTIAL_SUCCESS`。
5. 断点续跑：SQLite 持久化 + `resume(retry_failed=True)`；输出已成功的任务不重跑。
6. 阻断语义：`CapabilityBlocked` → `BLOCKED` + `GAP:` 前缀，禁止被上游重试循环重跑。

## 5. 扩展点

| 扩展 | 方式 | 是否改核心 |
|---|---|---|
| 新能力 | `ksk_plugins/<id>/plugin.yaml` + `plugin.py` | 否 |
| 新模型 | `models.yaml` providers/routes | 否（配置） |
| 新业务域 | `planner.py` 增加 domain plan | 是（已记录） |
| 新 QC 维度 | `video/editorial_qc.py` | 是 |

## 6. 关键流程

### 6.1 视频生产

见 `VIDEO_PIPELINE.md`；授权在素材层拦截，发布层独立判定。

### 6.2 故障恢复

```
任务失败 → 重试(policy) → fallback 能力 → 仍失败?
  必选: FAILED → 下游 BLOCKED → 工作流 FAILED
  可选: SKIPPED → 工作流 PARTIAL_SUCCESS
素材缺口: BLOCKED(GAP:) → 保留 Brief/Storyboard/EDL → 补授权素材 → replace_assets → 重算
```

### 6.3 模型降级

```
路由候选 → 无 key 跳过 → 请求（provider timeout）→ 超时/4xx/5xx/格式错
→ 下一个候选 → … → 本地规则（local_handler）→ 全失败 ModelUnavailable
```

## 7. 数据与隐私

- 任务输入/输出落 SQLite；模型日志只记 provider/model/tokens/latency，不记完整提示词。
- 授权台账逐工作流落盘；发布报告单独落盘。
- 看板只读，不渲染任何 API Key 或输入内容。
