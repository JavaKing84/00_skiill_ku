# 00_skiill_ku 2.0 最终交付报告

- 交付日期：2026-12-09（初版）· 验收复跑：2026-12-10
- 仓库：`/home/user/Dev/Projects/pyproject/00_skill_ku`（develop）
- 目标：把 Skill 库升级为可被 Trae/MCP 调用的 Agent 插件平台，并重构视频剪辑创作决策链
- 结论：**核心运行时与视频导演链路已真实跑通**；3 类素材 30s 成片均通过技术 QC 与 Editorial QC；未配置的模型/业务域如实标 BLOCKED

---

## 1. 升级前架构问题

完整审计见 [PLUGIN_PLATFORM_AUDIT.md](./PLUGIN_PLATFORM_AUDIT.md)。摘要：

| 问题 | 事实 |
|---|---|
| 注册表不执行 | `CAPABILITY_REGISTRY.yaml` 只被 `tests/test_registry.py` 做字段校验 |
| 无统一入口 | 无 MCP Server、无 CLI 总入口，靠模型读 SKILL.md 后手动跑脚本 |
| 无调度器 | 无 DAG、无 task_id、无状态机、无重试/恢复/取消 |
| 无任务状态 | 只有脚本级 JSON 报告；无法知道哪一步失败 |
| 无插件管理 | requirements 重复冲突（imageio-ffmpeg 7.1/0.8.1）；无锁/健康/权限/回滚 |
| 无模型路由 | 无 token/费用/缓存/预算/视觉守卫 |
| 视频无导演层 | EDL 之前没有 Story Brief、选镜评分、粗剪门禁、Editorial QC |
| 业务域缺失 | 克隆中没有 `03_design/`、`05_school/`；`techradar.db` 未跟踪 |

升级前可被程序调用的能力：**0 项**。

---

## 2. 新架构

```text
Trae / CLI / MCP Client
        ↓
MCP Server (stdio JSON-RPC, 15 tools)
        ↓
Global Orchestrator (intent → plan → workflow)
        ↓
DAG Scheduler + SQLite state
        ↓
Capability Registry (runtime-read)
        ↓
Python executors + subprocess adapters
        ↓
Plugin Manager · Model Router · Video Director
```

新增代码：

| 模块 | 作用 |
|---|---|
| `ksk_platform/registry.py` | 读取/校验注册表、entrypoint、健康检查、依赖检查 |
| `ksk_platform/state.py` | workflow/task/event/model_call/plugin_state，WAL SQLite |
| `ksk_platform/dag.py` | 并发、依赖、优先级、超时、重试、降级、审批、暂停/恢复/取消 |
| `ksk_platform/executor.py` | Python callable + subprocess 适配器；既有脚本不改 |
| `ksk_platform/router.py` | 模型路由、真实 `/models` 探测、token/费用、缓存、预算、视觉守卫 |
| `ksk_platform/planner.py` | 意图识别、参数抽取、视频/爬虫/情报 DAG 计划 |
| `ksk_platform/orchestrator.py` | 统一任务入口、状态、恢复、doctor |
| `ksk_platform/plugin_manager.py` | 插件目录/健康/权限/冲突/安装回滚/锁 |
| `ksk_platform/mcp_server.py` | 真实 MCP stdio Server |
| `ksk_platform/video/*` | 素材理解、Story、选镜、连续性、Storyboard/EDL、粗剪、Editorial QC、交付 |

---

## 3. 插件运行时设计

- **协议**：MCP `2024-11-05`，newline-delimited JSON-RPC stdio；不伪造 Trae 私有插件格式。
- **工具**：15 个，覆盖健康、能力、计划、执行、视频、状态、恢复、暂停/取消/审批、模型、插件。
- **参数校验**：每个工具声明 JSON Schema；能力声明 `input_schema/output_schema`。
- **超时**：任务级 `timeout_sec`，Python callable 超时后不再阻塞调度；子进程 `subprocess.run(timeout)`。
- **重试**：任务/能力 `retry_policy`，有限次数 + 退避；非重试错误不空转。
- **异常**：失败写 `FAILED` + error + event；下游 `BLOCKED`，不伪装成功。
- **多客户端**：CLI、MCP、Trae 共用同一 `Orchestrator` 与 SQLite。
- **自检**：`ksk doctor` 检查 Python/ffmpeg/ffprobe/依赖/注册表/插件/模型/DB。
- **状态**：`.ksk/ksk.db`；工作区 `.ksk/workspaces/<workflow_id>`。

真实 MCP 验证：

- `tests/test_ksk_mcp.py`：initialize / tools/list / tools/call doctor / capabilities / plan / status / ping / 未知工具错误。
- `tests/test_ksk_mcp_video.py`：通过 MCP `tools/call ksk_video_produce` 真实执行 9 个任务到 `SUCCEEDED`，并回查技术/Editorial 输出。

> Trae 配置已写入 `~/.trae-cn/mcp.json`；MCP 协议已实测，但 Trae UI 重启后的工具列表未在本次会话内观察，需用户重启 Trae 确认。

---

## 4. 调度引擎设计

- 词表/关键词→意图；参数抽取（时长/画幅/平台/素材/类型）。
- 注册表校验能力存在且可执行后才生成计划。
- DAG 创建前做唯一 ID、依赖存在性、环检测。
- 任务 ID 全局化为 `<workflow_id>__<local_id>`，避免跨工作流冲突。
- 调度循环：依赖满足→READY→原子 claim→RUNNING；并发上限；优先级排序。
- 失败处理：重试→fallback 能力→FAILED；下游 BLOCKED。
- 暂停：停止派发新任务；恢复：RUNNING/RETRYING 重置为 READY；BLOCKED 仅在上游成功后解除。
- 取消：PENDING/READY/WAITING 任务 CANCELLED；运行中任务收尾。
- 审批：`WAITING_APPROVAL`，`ksk_approve` 后继续。
- 证据：`tests/test_ksk_dag.py` 覆盖并发/依赖/环/重试/超时/阻断/审批/暂停/恢复/取消/崩溃恢复。

---

## 5. 能力注册与插件管理

- 注册表 v2：46 项能力，17 项 runtime entrypoint。
- 必填：`id/name/domain/description/entrypoint/input_schema/output_schema/dependencies/required_plugins/required_models/permissions/timeout/retry_policy/fallback/health_check/acceptance_tests/status`。
- 旧条目保留；历史 Windows PASS 降级 `NOT_TESTED` 并注明来源。
- 禁止注册不存在的能力：`registry.validate()` 会检查 entrypoint 文件/模块与健康检查；测试证明。
- 插件目录 12 项；健康/权限/冲突/ dry-run/回滚/锁；第三方真实安装需 `--approve`，有权限声明还需 `--allow-permissions`。
- 远程 API/MCP 只生成配置候选，不写密钥。
- 证据：`tests/test_ksk_registry.py`、`tests/test_ksk_plugin_manager.py`。

---

## 6. 外部插件选型依据

完整见 [PLUGIN_RESEARCH.md](./PLUGIN_RESEARCH.md)。GitHub API 实测（2026-12-09）：

| 项目 | Stars | Forks | License | 最近 push | 决策 |
|---|---:|---:|---|---|---|
| yt-dlp | 214,193 | 19,061 | Unlicense | 2026-12-09 | 可选，不默认安装 |
| MCP Python SDK | 25,109 | 4,226 | MIT | 2026-12-01 | 参考；本项目直接实现协议 |
| faster-whisper | 27,376 | 2,371 | MIT | 2026-11-25 | 可选，不默认安装 |
| PySceneDetect | 5,796 | 621 | BSD-3-Clause | 2026-12-05 | **采用** |
| OpenCV-python | 5,483 | 1,060 | MIT | 2026-11-25 | **采用**（headless） |
| Pillow | 14,058 | 2,701 | HPND | 2026-12-09 | **采用** |
| numpy | 33,692 | 13,111 | BSD-3-Clause | 2026-12-08 | **采用** |
| PyYAML | 2,995 | 657 | MIT | 2026-11-20 | **采用** |
| FFmpeg | 69,130 | 14,921 | LGPL/GPL | 2026-12-09 | **采用完整构建** |

DSH 市场：确认为 DeepSeek Harness / Cordis 生态，插件依赖 DSH 宿主；**不移植 DSH 运行时**，只把其索引当作上游项目线索。详见报告。

---

## 7. 视频导演引擎

- 输入：创作目标、素材、参考视频（可选）、目标时长、平台、受众、风格、旁白/文字。
- 输出：主题、核心观点、叙事结构、情绪走向、镜头规划、顺序、时长、声音规划、节奏、完整 Storyboard、可执行 EDL。
- 强制顺序：素材理解 → Story Brief → 选镜 → Storyboard → EDL → 粗剪 → 精剪 → QC。
- 代码：`ksk_platform/video/story.py`、`selector.py`、`continuity.py`、`storyboard.py`、`render.py`、`editorial_qc.py`、`pipeline.py`。

---

## 8. 叙事工作流

内置 6 类结构：

- 宣传片：Hook → 痛点 → 亮相 → 价值 → 场景 → 强化 → CTA
- 人物故事：介绍 → 背景 → 冲突 → 行动 → 转折 → 结果 → 收束
- 纪录片：背景 → 发展 → 证据 → 冲突 → 意义
- 知识科普：问题 → 误区 → 原理 → 例子 → 结论 → 行动
- 电影混剪：情绪建立 → 主题 → 冲突 → 积累 → 高潮 → 收束
- 通用：钩子 → 背景 → 发展 → 高潮 → 收束

每个节点包含：目的、观众问题、为什么看、连接前后、情绪、画面要求、声音要求、信息、目标时长、旁白行。
时长按目标比例分配并精确校正；无 API key 时用规则规划，有文本模型时可细化但必须通过 JSON 校验。

---

## 9. 镜头分析和视觉理解

- 本地：ffprobe、PySceneDetect 切分、代表帧（头/中/尾，长镜头加密）、PIL/numpy 亮度/对比度/饱和度/锐度/色温、帧差运动、dHash 相似、可选 OpenCV Haar 人脸。
- 缓存：按文件指纹缓存素材档案与帧。
- 未知：镜头运动类型、构图、主体位置、情绪、场景语义在无视觉模型时明确 `UNKNOWN`；不把单帧当运动证据，不把亮度当情绪。
- 成本控制：只抽样代表帧，不把整段视频所有帧送给模型；视觉模型未配置时不会调用文本模型看图。
- 局限：本机无视觉模型/ASR/人脸权重；语义标签依赖用户 sidecar 或后续视觉 provider。

---

## 10. Storyboard 与 EDL

- Storyboard 每行：时间、故事阶段、镜头内容、功能、声音、字幕、理由、评分、证据。
- EDL 每段：`source_file/source_in/source_out/timeline_in/timeline_out/story_beat/shot_role/reason/transition/audio_source/subtitle/score/evidence`。
- 校验：字段完整、源文件存在、源区间合法、时间轴无空隙/重叠、理由非空、总时长匹配。
- 渲染：`montage_edit.py` 按 EDL 逐段渲染；`compare_render_to_edl()` 校验段数/顺序/时长；不一致拒绝交付。
- 实测：promo 10/10、interview 9/9、narrative 8/8 段一致（2026-12-10 复跑）。

---

## 11. 视频前后对比

同一 30s 素材、同一目标。Before 是旧链路可产生的“文件名顺序等长拼接”；After 是导演工作流。

| 指标 | Before | After |
|---|---|---|
| 故事节点覆盖 | 0/7 | 7/7 |
| 技术 QC | PASS | PASS |
| Editorial 总分 | 46.0 | **93.0** |
| Editorial 结论 | FAIL | PASS |
| 可交付 | 否 | 是 |
| 每段有选择理由 | 否 | 是 |

分项：叙事 0→25，相关 11.7→18，连续 10→18，节奏 7.3→15，声音 7→7，技术 10→10。
证据：[VIDEO_BEFORE_AFTER.md](./VIDEO_BEFORE_AFTER.md) / [VIDEO_BEFORE_AFTER.json](./VIDEO_BEFORE_AFTER.json)。

---

## 12. 单元测试结果

2026-12-10 全量复跑（`.venv/bin/python tests/run_all.py`）：
**PASS 15 / PENDING 1 / BLOCKED 7 / FAIL 0**，报告 `_reports/archive/TEST_REPORT_20261210_235244.md`（本机另有 `_reports/` 副本）。

| 测试 | 结果 | 关键断言 |
|---|---|---|
| `test_ksk_state.py` | PASS | 持久化/重开/claim/恢复/审批/暂停/取消 |
| `test_ksk_dag.py` | PASS | 并发/依赖/环/重试/超时/阻断/审批/暂停/恢复/取消/崩溃 |
| `test_ksk_registry.py` | PASS | 46 项 / 17 runtime / entrypoint / 健康 / plan 消费 |
| `test_ksk_intent.py` | PASS | 用户例句→9 步视频 DAG；techradar 缺库拒绝；design/jobsearch 未迁移拒绝；generic 不误触发 |
| `test_ksk_router.py` | PASS | 真实本地 HTTP / usage / cost / cache / 视觉守卫 / 本地降级 / 预算 / 不泄露密钥 |
| `test_ksk_plugin_manager.py` | PASS | 权限门 / dry-run / 配置候选 / 系统拒绝 / 锁 / 健康 |
| `test_ksk_video_director.py` | PASS | Story/选镜/EDL/连续/ASR 切词/重复/不足素材；Editorial 92.9 |
| `test_ksk_mcp.py` | PASS | 真实 stdio initialize/tools-list/tools-call/ping/error |
| `test_ksk_mcp_video.py` | PASS | MCP 调用视频 9 任务全部 SUCCEEDED |
| `test_ksk_video_e2e.py` | PASS | 3 类素材技术 PASS、Editorial ≥80、交付批准 |
| `test_registry.py`（旧） | PASS | 46 项字段/状态/适配文档 |
| `test_video_pipeline.py`（旧） | PASS | 合成视频/参考分析/技术 QC/dry-run（自动解析 ffmpeg） |
| `test_skillkit_contract.py`（旧） | PASS | 去重/断点/脱敏/清单 |
| `test_crawl_tools.py`（旧） | PASS | 抽取/矩阵/探测/编码/凭据规则 |
| `test_techradar.py`（旧） | PASS | 建表/URL 去重/状态机/insight/run 台账 |
| `test_remediation.py`（旧） | PENDING | FTS/时间/标签/来源/关联/状态机/四周期/BGM 闸门通过；字幕渲染缺 drawtext+中文字体 |
| 5 套 techradar DB 依赖测试 | BLOCKED | `techradar.db` 未随仓库分发；退出码 3，不冒充 PASS/FAIL |
| `skill_sync_check.py` / `test_triggers.py` | BLOCKED | 客户端 Skill 壳/全局规则未安装；安装后可用 `ksk install-trae --apply` 复跑 |

---

## 13. 集成测试结果

`tests/test_ksk_video_e2e.py` 三类素材（14s、360x640，自动化）全部通过：
promo / interview / narrative 均技术 PASS、Editorial ≥80、交付批准。

2026-12-10 持久化 30s 主案例（540x960，真实产物，当前代码复跑）：

| 案例 | 工作流 | 时长 | 段/节点 | 粗剪 | 技术 QC | Editorial | 交付 |
|---|---|---|---:|---:|---|---:|---|
| 科技产品宣传片 | `wf_20261210234752_84407ee9` | 29.988s | 10/7 | 1 次通过 | PASS | 93.0 | 是 |
| 人物访谈故事 | `wf_20261210234811_4529f6d2` | 29.821s | 9/7 | 1 次通过 | PASS | 92.3 | 是 |
| 叙事短片 | `wf_20261210234830_a6f429ae` | 30.021s | 8/6 | 1 次通过 | PASS | 92.4 | 是 |

独立复核（PyAV，不依赖渲染脚本）：三片均为 H.264 540x960 / ~29.73fps / AAC 48kHz，
SHA256 与交付清单一致，12 类产物全部存在（Story Brief、选镜、Storyboard、EDL、
粗剪、联系表、edl_approved、render_report、技术 QC、Editorial QC、交付清单、交付报告）。

证据：

- `_reports/archive/ACCEPTANCE_20261210.json`（工作流、分数、产物路径、模型统计）
- `_reports/archive/ACCEPTANCE_VERIFY_20261210.json`（独立探测、哈希、产物存在性）
- `.ksk/workspaces/<workflow_id>/`（成片与全部中间产物）

CLI 端到端复验：`scripts/ksk video produce ...` 真实跑通 14s 竖屏（360x640），
工作流 `wf_20261210235653_01cbf7ef` 的 9 个任务全部 SUCCEEDED，`ksk status` 回查一致。

---

## 14. 真实 MCP 验证

- `tests/test_ksk_mcp.py`：真实 spawn `python -m ksk_platform.mcp_server`，通过 stdio 完成 initialize → tools/list（15 个）→ tools/call（doctor/capabilities/plan/status）→ ping → 未知工具 -32601；PASS。
- `tests/test_ksk_mcp_video.py`：通过 MCP `tools/call ksk_video_produce` 真实执行视频工作流到 `SUCCEEDED`，再通过 `ksk_status` 回查 `video_technical_qc` PASS 与 `video_editorial_qc.delivery_approved=true`；PASS。
- 2026-12-10 复验（`_reports/archive/MCP_VERIFICATION.json`）：serverInfo `00-skill-ku-platform 2.0.0`、protocol `2024-11-05`、15 tools、`ksk_doctor.ok=true`、`ksk_capabilities(domain=video)` 返回 17 条（9 条可执行视频能力 + 旧条目/素材搜索 BLOCKED）、ping 正常。
- 启动位置验证：从 `/tmp` 以 `PYTHONPATH=<repo>` + venv python 启动，initialize/tools-list 正常返回，证明 Trae 配置不依赖 cwd。
- 配置：`~/.trae-cn/mcp.json` 已写入 `00-skill-ku` stdio server；Trae 重启后应出现工具。协议已证明，UI 工具列表尚未在本次会话观察。

---

## 15. Token 与费用对比

- 默认路径：本地规则规划（`local/rule-based`）；无 API key，无真实 LLM 调用。
- 2026-12-10 三个 30s 工作流各记录 1 次路由尝试（DeepSeek 不可用→本地规则），
  prompt tokens 分别为 635 / 745 / 698，completion 0，**费用 $0**。
- `model_calls` 记录 prompt/completion tokens、cost、cached、latency；`ksk models` 可查。
- 若配置 DeepSeek：文本任务走 `deepseek-chat`，复杂规划走 `deepseek-reasoner`；预算默认 $2/工作流；缓存命中不重复计费；超预算降级/失败。
- 视觉任务只有声明 `supports_vision: true` 的 provider 可接；DeepSeek 文本模型不会接收图片。

> 没有真实付费调用，因此不提供“升级前 vs 升级后账单”对比；提供的是路由与计量能力已实测、当前费用为 0 的事实。

---

## 16. 未完成事项与真实阻塞

| 事项 | 状态 | 原因 |
|---|---|---|
| Trae UI 工具列表最终确认 | 待重启 | 配置已写入；本次会话无法重启 Trae 观察 UI |
| 真实 DeepSeek 调用 | 未配置 | 无 `DEEPSEEK_API_KEY`；不伪造费用/结果 |
| 视觉理解模型 | 未配置 | 无视觉 provider；画面语义/景别/情绪保持 UNKNOWN |
| 词级 ASR / 对白切点 | 未配置 | faster-whisper 未安装；speech_cut 检查如实 UNKNOWN |
| 人脸/人物一致性 | 未启用 | `02_video/models/` 无人脸权重；person_scan 不在主链路 |
| BGM/混音 | 未启用 | 无已登记授权 BGM；未伪造音乐 |
| 字幕烧录 | 未实现 | 当前 FFmpeg 构建无 drawtext；EDL 有 subtitle 字段，渲染未烧字幕 |
| 旧数据依赖测试 | BLOCKED | `techradar.db` 未随 git 跟踪；5 套旧测试返回退出码 3，不冒充 PASS |
| 客户端壳/规则同步 | BLOCKED | 本机未安装 `~/.trae-cn/skills` 壳与 user_rules；安装后可复跑 |
| `test_remediation` 字幕渲染 | PENDING | 需 drawtext + 中文字体；其余断言通过 |
| 1080x1920 全尺寸 | 未作为验收 | 验收用 540x960 控制 CPU 时间；代码支持任意尺寸 |
| `03_design/` / `05_school/` | BLOCKED | 当前克隆不存在这两个目录 |
| DSH 插件移植 | 未做 | DSH/Cordis 宿主专用；按约束只复用上游通用项目 |
| 真实版权素材测试 | 未做 | 测试用本地合成素材（owned）；真实素材需用户提供授权 |
| 自动发布 | 未做 | 平台明确禁止自动公开发布 |

---

## 17. 新机器安装指南

见 [INSTALLATION_GUIDE.md](../INSTALLATION_GUIDE.md)。最短路径：

```bash
cd 00_skill_ku
bash scripts/install.sh
scripts/ksk doctor
scripts/ksk install-trae --apply
.venv/bin/python tests/test_ksk_video_e2e.py
```

- Ubuntu 24.04 主支持；Windows 用 `.venv\Scripts\python.exe`，ffmpeg 放 PATH 或设 `KSK_FFMPEG/KSK_FFPROBE`。
- 不需要 sudo 安装 ffmpeg：imageio-ffmpeg 自带完整构建。
- 依赖固定版本；第三方可选依赖默认不装，需显式批准。

---

## 18. Trae 实际使用指南

1. 重启 Trae，确认 MCP `00-skill-ku` 出现 15 个工具。
2. 直接说需求：

```text
检查所有专业能力
分析这几个视频素材
使用我的素材制作 60 秒竖屏宣传片
把这段访谈剪成 30 秒人物故事
检查任务执行状态
恢复上次失败的工作流
```

3. 对应工具：`ksk_doctor` / `ksk_capabilities` / `ksk_video_analyze` / `ksk_video_produce` / `ksk_status` / `ksk_resume`。
4. 首次跑视频会生成 `.ksk/workspaces/<id>/`；先看 `05_rough/work_v1/contact_sheet.jpg` 与 `08_editorial/editorial_qc.md`，再看 `06_final/final.mp4`。
5. 交付前人工看片；Editorial 自动分不是审美结论。
6. 不自动发布；需要发布时先 dry-run，再逐次人工批准。

---

## 附：失败与修复记录（真实）

| 问题 | 现象 | 修复 |
|---|---|---|
| 时间轴字段不一致 | 粗剪 `KeyError: 'source'` | 连续性检查同时支持 `source/source_file`；EDL 增加 `shot_id` |
| 故事顺序误判 | 节点全缺失 | 连续性读 `story_beat` 而非仅 `beat_id` |
| 重复镜头 | 7 个素材凑 8 段导致重复硬失败 | 选镜禁止静默复用；不足素材报 shortfall；测试素材扩到 9 个 |
| 技术 QC 冻结 | 静态合成片 freeze 4.46s FAIL | QC 正确拦截；为测试片增加运动/噪声后 PASS（真实问题真实修复，不调低阈值） |
| 任务 ID 冲突 | 第二工作流 UNIQUE 失败 | 任务 ID 全局化为 `<workflow_id>__<local_id>` |
| 失败下游抢跑 | resume 后 BLOCKED 任务 ReferenceError | `retry_failed` 只重置 FAILED；BLOCKED 仅在上游成功后解除 |
| ffmpeg 裁剪版 | `volume/setpts/mjpeg` 不存在 | 运行时优先 imageio 完整构建；`tool_env()` 生成 bin 链接并注入 PATH |
| 相对路径 concat | `parts/parts/...` 找不到 | `montage_edit.py` concat 列表改绝对路径 |
| 旧测试假失败 | 缺 `techradar.db`/未装客户端壳时 7 套旧测试直接 FAIL | 统一退出码 3=BLOCKED；`run_all` 单列，不冒充 PASS/FAIL |
| 旧测试 Windows 硬编码 | `trigger_cases.yaml` 指向 `C:\Users\26808\...` | 改为 `~/.trae-cn/user_rules/*`；新增 `test_ksk_intent` 用真实 planner |
| 生命周期误写真实库 | `lifecycle_run.py` 备份/统计固定用 `DB_DEFAULT`，临时库测试会创建空真实库 | 改用 `--db` 参数；`test_remediation` 复跑不再产生空库 |
| 渲染字体 Windows 硬编码 | `render.py` 固定 `C:\Windows\Fonts\msyhbd.ttc`，无字幕也强制要求 drawtext | 跨平台字体发现 + `KSK_SUBTITLE_FONT`；仅字幕路径要求 drawtext/字体 |
| 脚本依赖 cwd | 从仓库外运行 `scripts/ksk` / install 脚本找不到包 | 脚本注入 `PYTHONPATH` 或在安装/更新脚本内 `cd` 仓库根 |

这些记录对应工作流事件、测试日志和报告，不是事后编造。
