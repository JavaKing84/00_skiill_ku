# PHASE2 任务清单（收尾）

- 基线：`develop` @ `4dd6f22`，工作区干净，Gitee 与本地一致
- 环境：Ubuntu 24.04 / Python 3.12.3；bwrap 可用；系统 ffmpeg 6.1.1（含 drawtext）；Noto CJK
- 状态：DONE / PARTIAL / BLOCKED

## P0 Coding Agent Runtime

| ID | 任务 | 状态 | 证据 |
|---|---|---|---|
| P0-1 | 工具注册表（11 个有界工具） | DONE | `agent/tools.py` |
| P0-2 | 输入校验/路径 jail/超时/权限/结构化错误 | DONE | `test_ksk_agent_tools` 25 |
| P0-3 | 状态机 + 事件 + step 持久化 | DONE | `agent/state.py`、`test_ksk_agent_control` |
| P0-4 | Plan→Act→Observe→Evaluate→Replan + 预算 | DONE | `agent/runtime.py` |
| P0-5 | 取消 + 恢复 + 幂等副作用 | DONE | control/runtime 测试 |
| P0-6 | 危险操作审批门 | DONE | 删除工具 + console 审批 |
| P0-7 | 真实 Bug 修复 E2E（含失败迭代） | DONE | `test_ksk_agent_runtime` 13 |
| P0-8 | 失败恢复案例（拒绝假成功/无模型/超时/取消） | DONE | runtime + control |
| P0-9 | 真实 LLM 驱动 | BLOCKED_AUTH | 无模型凭据；ScriptedModel 仅为测试替身 |

## P1 插件安全隔离

| ID | 任务 | 状态 | 证据 |
|---|---|---|---|
| P1-1 | PluginRuntime（bwrap/subprocess） | DONE | `sandbox.py` |
| P1-2 | FS/网络/超时/RLIMIT 强制 | DONE | `test_ksk_sandbox` 13 |
| P1-3 | 越权读/写、断网、超时、崩溃隔离 | DONE | 同上 |
| P1-4 | 插件 DAG 在沙箱中运行 | DONE | `test_ksk_plugin_sdk` 16 |
| P1-5 | 多租户/seccomp/外部命令过滤 | BLOCKED | 系统能力未实现，文档不宣称 |

## P2 视频语义

| ID | 任务 | 状态 | 证据 |
|---|---|---|---|
| P2-1 | 语义结构 + provenance/confidence/status | DONE | `video/semantics.py` |
| P2-2 | 视觉 Provider 接口 + UNOBSERVED | DONE | `test_ksk_video_semantics` 14 |
| P2-3 | 接入 material_ingest / selector | DONE | 同上 + 视频回归 |
| P2-4 | 真实视觉模型观察 | BLOCKED_EXTERNAL | 无可用多模态模型 |

## P3 学院模型

| ID | 任务 | 状态 | 证据 |
|---|---|---|---|
| P3-1 | A/B 分阶段探测 | DONE | `COLLEGE_MODELS_PROBE.json`（均 401） |
| P3-2 | 12 项能力矩阵脚本 | DONE | `scripts/college_model_matrix.py` |
| P3-3 | 认证后能力 | BLOCKED_AUTH | 无 `KSK_QWEN_*` 密钥 |

## P4 Web 控制台 / 历史阻塞 / CI

| ID | 任务 | 状态 | 证据 |
|---|---|---|---|
| P4-1 | Token 鉴权 + root 白名单 + 创建/查询/取消/批准 | DONE | `test_ksk_console` 16 |
| P4-2 | 危险动作二次确认；取消为协作式 | DONE | 同上 |
| P4-3 | drawtext / 字幕烧录 | DONE | 安装 ffmpeg 6.1.1；`test_ksk_subtitles` 3 |
| P4-4 | render.py `apad` 挂起 / 静音 NaN | DONE | 修复并测试 |
| P4-5 | techradar.db 7 个旧套件 | BLOCKED_DATA | 业务库不随仓库分发，拒绝造伪数据 |
| P4-6 | GitHub Actions CI | DONE | run `48738111729` success（PASS 29/BLOCKED 8/FAIL 0） |

## 交付文档

| 文档 | 状态 |
|---|---|
| `PHASE2_FINAL_REPORT.md` | DONE |
| `PHASE2_ARCHITECTURE.md` | DONE |
| `AGENT_RUNTIME.md` | DONE |
| `PLUGIN_SANDBOX.md` | DONE |
| `VIDEO_SEMANTIC_PIPELINE.md` | DONE |
| `COLLEGE_MODEL_CAPABILITY_MATRIX.md` | DONE（BLOCKED_AUTH 如实记录） |
| `WEB_CONSOLE.md` | DONE |
| `TEST_EVIDENCE.md` | DONE |
| `PHASE2_ROADMAP.md` | DONE |
| `PHASE2_EXECUTION_LOG.md` | DONE |
| `PHASE2_TASK_TRACKER.md` | DONE |
