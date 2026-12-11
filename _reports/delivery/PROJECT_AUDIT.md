# 项目审计报告（2026-12-11，基线 2.2）

- 仓库：`/home/user/Dev/Projects/pyproject/00_skill_ku`
- 分支：`develop`；远程：Gitee `origin`（`git@gitee.com:ma-lichen/skill_ku.git`）+ GitHub `JavaKing84/00_skiill_ku`
- 审计方式：读代码 + 跑测试 + 查 SQLite 实际状态，不按目录名推断
- 结论：**调度层真实存在且可执行**；主要缺口在“插件隔离、视觉/代码能力、授权之外的外部依赖”，不在“有没有调度器”

---

## 1. 逐项回答

| # | 问题 | 当前实现 | 代码位置 | 缺陷（修前） | 后果 | 修复 |
|---|---|---|---|---|---|---|
| 1 | 独立调度层 | 有 | `ksk_platform/{planner,dag,executor,orchestrator,state}.py` | 无 | — | 保持 |
| 2 | Planner/Executor/Orchestrator 职责 | Planner 只产计划；Runner 执行；Orchestrator 做门面 | 同上 | 2.0 时 `_video_plan` 把素材/音乐/发布职责漏掉 | 工作流不完整 | 2.1 补 11/12 步 DAG |
| 3 | Skill 是否只是静态提示词 | 不全是：21 个 runtime capability 有 `python:` 入口；Skill 文档仍是提示层 | `CAPABILITY_REGISTRY.yaml`、`ksk_platform/video/*` | 文档型 Skill 与可执行能力没有强绑定 | 容易“看起来有、跑不起来” | 注册表 `status=PASS` 必须有真实入口 + 健康检查 |
| 4 | 能力独立注册/发现/调用/测试 | 有 | `registry.py`、`plugins.py` | 2.1 前扩展需改核心 YAML | 第三方难扩展 | 2.2 增加 `ksk_plugins/*/plugin.yaml` 自动发现 |
| 5 | 多能力组合复杂工作流 | 有 | `planner.py` 的 domain plan | 只有 video/crawler/techradar 等固定模板 | 新组合要写代码 | 注册表驱动 + DAG 组合；新域仍需 planner 模板（已记录为路线图） |
| 6 | DAG 依赖 | 有 | `dag.validate_plan`（唯一 ID、依赖存在、环检测） | 无 | — | 保持 |
| 7 | 并行执行 | 有 | `WorkflowRunner` 线程池 `max_workers` | 并发写同一输出未做细粒度锁 | 极端情况下产物覆盖 | 任务输出目录按 task 隔离；状态写入 SQLite 串行化 |
| 8 | 暂停/恢复/重试/取消 | 有 | `orchestrator.py`、`state.reset_for_resume` | 素材替换无入口 | 只能新建工作流 | 2.1 `replace_assets` + `reset_workflow_tasks` |
| 9 | 统一状态管理 | SQLite WAL | `state.py`（workflows/tasks/events/model_calls/approvals） | 2.1 前无 `PARTIAL_SUCCESS`，可选任务失败=整体 FAILED | 非关键失败夸大 | 2.2 可选任务失败→`SKIPPED`，工作流→`PARTIAL_SUCCESS` |
| 10 | 统一错误处理 | 重试/超时/fallback/阻断 | `executor.py`、`dag.py` | 素材问题被当作代码异常 | 全链失败 | 2.1 `CapabilityBlocked` → `BLOCKED` + `GAP:` |
| 11 | 部分失败 | 2.1 起有 | 同上 | 2.0 单文件分析失败即整体失败 | 素材浪费 | 素材级隔离 + 可选任务语义 |
| 12 | 工具权限控制 | 注册表声明 `permissions`；发布前授权门禁 | `licensing.py`、`publish.py`、`plugins.py` | 无 OS 级沙箱 | 插件可越权读文件 | **未修复**，明确记录为限制 |
| 13 | 独立质量检查 | 技术 QC + Editorial 100 分 | `video/render.py`、`video/editorial_qc.py` | 授权曾混入编辑评分 | 单个 UNKNOWN 素材压垮成片 | 2.1 分离授权与评分 |
| 14 | 可追溯执行记录 | events/model_calls/artifacts | `state.py`、各 stage 输出 JSON | 模型调用参数未全量落盘 | 排障信息不足 | 记录 provider/model/tokens/latency；提示词不落库（隐私） |
| 15 | 中间/最终成果交付 | workspace + manifest + CLI/MCP/看板 | `video/pipeline.py`、`webui.py`、`mcp_server.py` | 2.0 只有文件 | 演示困难 | 2.2 只读控制台 + `ksk license` |

---

## 2. 审计发现的关键缺陷（已修）

1. `story_brief_cap` 在 catalog 为空时回退到未过滤 profiles → 受限素材仍可入片（已修，测试 C 拦截）。
2. `replace_assets` 只改任务 input，而 `$input` 从 workflow context 解析 → 替换无效（已修，测试 F 拦截）。
3. 可选任务失败仍记为 FAILED → 工作流整体 FAILED（2.2 已修，`test_ksk_partial.py`）。
4. 模型 `timeout` 硬编码 120s，无法验证超时切换（2.2 改为 provider 级 `timeout_sec`）。
5. 探测只报“失败”，不区分 DNS/TCP/HTTP/凭据（2.2 增加 `stage` 字段）。

## 3. 仍然存在的真实缺口

- 插件为**进程内**加载，`permissions` 只声明不强制；不是安全沙箱。
- 没有 Coding Agent / Data Analyst 的独立 runtime 能力；不能演示“自动改代码”的真实流程。
- 视觉/ASR：学院模型是否多模态**未验证**（无凭据），当前视频分析仍是抽帧统计 + 规则，不宣称语义理解。
- `04_techradar/data/techradar.db` 不随仓库分发，7 个旧套件保持 BLOCKED。
- 本地 ffmpeg 构建无 drawtext，字幕烧录未启用。

## 4. 安全审计

- 仓库无 API Key：`.env` 被忽略；`_shared/secret_scan.py` 对暂存文件扫描 0 命中。
- 敏感信息只在环境变量读取；探测脚本不打印/不落盘密钥。
- 未提交视频、音频、SQLite、测试素材。
