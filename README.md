# 00_skiill_ku 2.6 — Agent 插件平台 + 四核生产力能力

> 升级日期：2026-12-09（初版）· 验收：2026-12-11
> 定位：不再是一本给模型读的操作手册，而是一个可以被 Trae / MCP 客户端直接调用的**插件运行时**：
> 能力注册 → 意图识别 → DAG 调度 → 任务状态 → 插件管理 → 模型路由 → 视频导演 → 双重 QC。

**产品范围（2.5 起）**：`01_crawler` · `02_video` · `03_design` · `04_techradar`，四个 Agent 连续编号。
求职/招聘相关 Agent 与 `_interview_prep` 已从工作区删除，仅保留 Git 历史。
`05_school` 经全仓与 Git 历史核查确认缺失，未编造。

---

## 1. 现在能做什么

| 能力 | 入口 | 状态 |
|---|---|---|
| Trae / MCP 客户端调用统一工具 | `scripts/ksk-mcp`（stdio JSON-RPC，15 tools） | MCP 协议已实测；Trae UI 工具列表待重启确认 |
| 一句话生成视频工作流 | `ksk_video_produce` / `scripts/ksk video produce` | 已实测 3 类素材 |
| 素材理解（镜头/音频/质量/缓存） | `video.material_ingest` | 已实测 |
| 素材检索（Openverse/Wikimedia/本地） | `video.material_search` | 已实测：免密钥，许可证逐条归一，UNKNOWN 不进成片 |
| 公开订阅（RSS/Atom/RDF） | `collect_feeds` / `feeds.collect` | 已实测：免凭据零依赖解析，ETag 增量，44 项断言 |
| 本地笔记（Markdown+SQLite） | `manage_notes` | 已实测：CJK 降级检索、归档可恢复、索引损坏自愈，48 项断言 |
| 本地文档处理（docx/xlsx/pptx/pdf） | `office_task` | 已实测：读写/公式/批量/体检，30 项断言 |
| 飞书通用适配器 | `lark_task` | 已实测（Mock transport 离线）：换 token/发消息/建文档，30 项断言 |
| 真实浏览器渲染 | `browser_task` | 已实测：Chromium 启动/定位/截图/无进程残留，12 项断言 |
| Story Brief（故事先行） | `video.story_brief` | 已实测 |
| 可解释选镜（评分+理由+证据） | `video.shot_select` | 已实测 |
| Storyboard / EDL | `video.storyboard` | 已实测 |
| 低清粗剪 + 联系表 + 叙事门禁 | `video.rough_cut` | 已实测 |
| 音乐分析（BPM/节拍/能量） | `video.music_analyze` | 已实测（本地合成节拍） |
| 审片反馈重剪 | `video.review_revise` | 已实测 |
| 精剪 + 技术 QC + Editorial QC | `video.final_render` / `video.technical_qc` / `video.editorial_qc` | 已实测 |
| 发布前授权检查 | `video.publish_check` / `ksk license <wf>` | 已实测（阻止/放行两态） |
| 任务查询/暂停/恢复/取消/审批 | `ksk_status` / `ksk_resume` / `ksk_pause` / `ksk_cancel` / `ksk_approve` | 单元测试 + MCP 测试 |
| 插件健康/依赖/权限/冲突/锁定 | `scripts/ksk plugins ...` | 已实测 |
| 模型路由/费用/缓存/预算/降级 | `ksk_platform/router.py` | 本地假 provider 实测；真实 DeepSeek 需配置密钥 |
| 爬虫正文抽取兼容接入 | `crawler.extract_article` | 本地 HTML 实测 |
| 统一正文抽取（SSR/SPA/验证码） | `crawler.extract_any` / `crawler.spa_render` | 已实测：真实 Chrome 158 渲染 JS，验证码返回 NEEDS_HUMAN |
| 技术情报检索 | `techradar.query` | 已实测：本地库 FTS5 查询；未初始化时明确 BLOCKED |
| 站点探测与适配选择 | `crawler.site_probe` | 已实测：SSR/SPA/验证码三态与 profile 选择 |
| 情报库初始化/持久化 | `techradar.init_db` / `techradar.ingest` | 已实测：integrity ok、幂等迁移、去重 |
| GitHub 仓库 / Issues 采集 | `techradar.collect_github` / `collect_github_issues` | 已实测：真实 API 5 条 + 3 条 |
| Stack Overflow 采集 | `techradar.collect_stackoverflow` | 已实测：真实 API 3 条 |
| Reddit / Folo 采集 | `techradar.collect_reddit` / `collect_folo` | 适配器完成；无凭据时 CREDENTIAL_MISSING，模拟 401 已测 |
| 花叔 Design 技能包校验 | `design.huashu_status` | 已实测：276 文件哈希、v3.4.2、MIT |
| 页面渲染与视觉事实检查 | `design.huashu_render_check` | 已实测：Chrome 截图 + 结构/空白/字号检查 |
| 情报简报生成 | `design.brief_render` | 已实测：Crawler 正文 → HTML → Chrome PASS |
| 情报视频计划 | `video.plan_from_brief` | 已实测：四 Agent DAG 末段，PLAN_ONLY 不渲染 |

完整状态与证据见 [`CAPABILITY_REGISTRY.yaml`](./CAPABILITY_REGISTRY.yaml)。

---

## 2. 快速开始（Ubuntu 24.04）

```bash
cd 00_skill_ku

# 1) 隔离环境 + 固定依赖
bash scripts/install.sh

# 2) 环境/注册表/插件/模型状态
scripts/ksk doctor
scripts/ksk agents
scripts/ksk tools
scripts/ksk capabilities --domain video

# 3) TechRadar：初始化本地库 + 真实采集 + 状态
scripts/ksk techradar init
scripts/ksk techradar collect --source github --query "mcp agent" --limit 5
scripts/ksk techradar stats

# 4) 生成 Trae MCP 配置（先只写候选；--apply 会备份并合并 ~/.trae-cn/mcp.json）
scripts/ksk install-trae
scripts/ksk install-trae --apply

# 5) 一句话做视频
scripts/ksk video produce "制作30秒竖屏科技产品宣传片，突出快和省" \
  --materials a.mp4 b.mp4 c.mp4 --duration 30 --aspect 9:16 --video-type promo

# 6) 跨 Agent：抓取网页 → Design 生成简报并做浏览器检查
scripts/ksk run "抓取并生成网页简报" --file page.html

# 7) 四 Agent：TechRadar → Crawler → Design → Video（PLAN_ONLY）
scripts/ksk run "技术情报做成视频" --query "agent" --duration 30

# 8) 查状态/恢复
scripts/ksk status --workflow <id>
scripts/ksk resume <id> --retry-failed
```

Windows：使用 `py -m venv .venv`、`.venv\Scripts\python.exe -m ksk_platform.cli`；
ffmpeg 放 PATH 或设 `KSK_FFMPEG` / `KSK_FFPROBE`。通用执行器不硬编码 Windows 路径。

---

## 3. 本地后端与可选适配器

六项历史阻断（C01 / C07 / C08 / C10 / C11 / C12）已全部换成本机可独立运行的实现：
公开订阅后端（RSS/Atom/RDF）、本地笔记后端（Markdown+SQLite）、本地文档后端
（docx/xlsx/pptx/pdf）、飞书通用适配器、Playwright 浏览器。边界、开关与降级方式见
[`docs/LOCAL_BACKENDS.md`](./docs/LOCAL_BACKENDS.md)。

## 4. 架构

```text
Trae / CLI / MCP 客户端
        ↓
MCP Server (ksk_platform/mcp_server.py, 15 tools, stdio JSON-RPC)
        ↓
Global Orchestrator (intent → capability plan → workflow)
        ↓
DAG Scheduler (SQLite: PENDING/READY/RUNNING/WAITING_APPROVAL/PAUSED/
               RETRYING/SUCCEEDED/PARTIAL_SUCCESS/FAILED/CANCELLED/BLOCKED)
        ↓
Capability Registry (CAPABILITY_REGISTRY.yaml + ksk_plugins/*/plugin.yaml)
        ↓
Python executors + subprocess adapters (既有脚本不改)
        ↓
Plugin SDK · Model Router · Video Director · Licensing · Web Dashboard
```

关键事实：

- **注册表被代码读取**：`ksk_platform/registry.py` 校验 entrypoint、健康检查；`Orchestrator.plan()` 拒绝未注册/不可执行能力。
- **状态持久化**：`.ksk/ksk.db`，进程重启后可查历史、恢复 RUNNING/FAILED。
- **不是 if/else 调度**：DAG 校验环、并发、优先级、依赖、超时、有限重试、降级、审批、暂停/恢复/取消。
- **模型路由不伪造视觉**：只有声明 `supports_vision: true` 的模型才接收图片；DeepSeek 默认文本。
- **视频不是提示词拼接**：每个镜头必须关联故事节点、评分、理由与证据；粗剪门禁不合格自动重排。

---

## 5. 视频导演

```text
素材理解 + 授权台账 → Story Brief → Music（BPM/节拍）→ 可解释选镜
→ Storyboard → EDL（节拍吸附）→ 低清粗剪 + 连续性/Editorial 门禁
→ 审片反馈重剪（可选）→ 正式渲染 → 技术 QC → Editorial QC
→ 交付清单 → 发布前授权检查
```

授权与创作解耦：`UNKNOWN/LICENSE_REQUIRED` 素材可以出内部草稿，但 `video.publish_check`
会阻止标记为可发布；`RESTRICTED` 素材不进入成片；单个素材失败只排除该素材。
素材全部不可用时保留 Story Brief / Storyboard / plan-only EDL，工作流 `BLOCKED` 而不是崩溃，
换入授权素材后 `replace_assets` 会整链重算。

产物（`.ksk/workspaces/<workflow_id>/`）：

- `01_materials/materials.json`、`asset_ledger.json`
- `02_story/story_brief.json|md`
- `03_selection/shot_selection.json`
- `04_storyboard/storyboard.json|md`、`edl.json`
- `05_rough/rough_v1.mp4`、`05_rough/work_v1/contact_sheet.jpg`、`edl_approved.json`、`asset_gap_report.json`
- `06_final/final.mp4`、`render_report.json`
- `07_qc/video_qc.json|md`
- `08_editorial/editorial_qc.json|md`
- `09_delivery/delivery_manifest.json`、`DELIVERY_REPORT.md`
- `10_music/music_analysis.json`、`11_publish/publish_check.json`、`PUBLISH_CHECK.md`

Editorial 100 分制：叙事逻辑 25 / 镜头相关性 20 / 连续性 20 / 节奏 15 / 声音设计 10 / 技术质量 10。
80 分为建议通过线；严重叙事断裂、对白词中被切、技术硬错误时总分再高也 FAIL。
授权不参与 Editorial 评分；能否公开发布只看 `publish_check.publish_allowed`。
自动评分不是人类审美判断，交付前必须人工看片。

真实对比：同一 30s 素材，旧式文件名等长拼接 46.0 分 / 0 节点；导演链路 93.0 分 / 7 节点。
见 [`_reports/archive/VIDEO_BEFORE_AFTER.md`](./_reports/archive/VIDEO_BEFORE_AFTER.md)。

### 4.1 插件、模型与看板（2.2）

```bash
ksk plugins sdk                 # 插件 SDK 健康与能力
ksk serve --port 8787           # 只读控制台：工作流/任务/失败节点
ksk models --probe              # 模型路由与探测（不打印密钥）
```

第三方能力只需 `ksk_plugins/<id>/plugin.yaml` + `plugin.py`，无需修改调度核心；
详见 `_reports/delivery/PLUGIN_SDK.md`。学院模型通过 `KSK_QWEN_PRIMARY_*` /
`KSK_QWEN_FALLBACK_*` 环境变量接入，主备切换与超时降级见 `_reports/delivery/MODEL_ROUTING.md`。
可选任务失败记为 `SKIPPED`，工作流降为 `PARTIAL_SUCCESS`，不会伪装成全成功。

### 4.2 Coding Agent 与沙箱（Phase 2）

```bash
ksk serve --port 8787                    # Agent 控制台（管理接口需 KSK_CONSOLE_TOKEN）
.venv/bin/python tests/test_ksk_agent_runtime.py   # 真实临时项目修 Bug
.venv/bin/python tests/test_ksk_sandbox.py         # bwrap 读写/网络/超时/崩溃隔离
```

- Agent 循环：Plan → Act → Observe → Evaluate → Replan；状态持久化、可取消、可恢复，
  危险操作（删除）暂停等待批准；`finish SUCCEEDED` 在测试失败时会被拒绝。
- 插件默认在 bwrap 中运行：项目根只读、仅工作区可写、默认断网；无 bwrap 时降级
  subprocess 并明确暴露真实边界。
- 视频语义：只有视觉模型输出才标记 `OBSERVED`；没有模型时全部 `UNOBSERVED`。

---

## 6. 目录

| 目录 | 内容 |
|---|---|
| `ksk_platform/` | 插件运行时、调度、状态、路由、MCP、插件管理、视频导演 |
| `ksk_platform/video/` | 素材理解、Story、选镜、连续性、Storyboard/EDL、粗剪、Editorial QC |
| `scripts/` | `ksk` CLI、`ksk-mcp`、安装/更新/卸载/健康检查 |
| `mcp/` | MCP manifest 与 Trae 配置模板 |
| `01_crawler/` | Crawler Agent：爬虫协议、适配器与 `crawler.extract_article` |
| `02_video/` | Video Agent：导演链、素材、授权、发布全量资产 |
| `03_design/` | Design Agent：huashu-design v3.4.2 原样资产 + 渲染检查 Runtime |
| `04_techradar/` | TechRadar Agent：采集脚本与情报库（数据库需本地初始化） |
| `adapters/` | 公共适配层（Trae / Workbuddy / Loomi / Claude Code / Generic） |
| `ksk_plugins/` | 插件集成与扩展 |
| `config/agents.yaml` | 四大 Agent 拓扑清单（目录、SKILL、runtime 前缀） |
| `docs/ARCHITECTURE.md` | 平台与四个 Agent 的边界、跨 Agent DAG、数据路径 |
| `tests/` | 平台单元测试、四 Agent 测试、MCP 协议、视频 E2E |
| `_reports/` | 审计、迁移与测试报告 |
| `_shared/` | skillkit 共享底座（旧脚本仍使用） |

> `05_school/` 不存在，相关能力未注册，不伪造 PASS。

---

## 7. 测试与证据

```bash
# 全量（旧套件 + 平台/四 Agent/视频）
.venv/bin/python tests/run_all.py
# 2026-12-11 实测：PASS 46 / PENDING 0 / BLOCKED 0 / FAIL 0
# 报告：_reports/FINAL_TEST_REPORT.md、_reports/TEST_REPORT_20261211_202223.md
# BLOCKED = 缺本地 techradar.db 或未安装客户端壳/规则，未执行断言，不冒充 PASS

# 平台层
.venv/bin/python tests/test_ksk_registry.py
.venv/bin/python tests/test_ksk_state.py
.venv/bin/python tests/test_ksk_dag.py
.venv/bin/python tests/test_ksk_intent.py
.venv/bin/python tests/test_ksk_router.py
.venv/bin/python tests/test_ksk_plugin_manager.py
.venv/bin/python tests/test_ksk_video_director.py
.venv/bin/python tests/test_ksk_agents.py
.venv/bin/python tests/test_ksk_cross_agent.py
.venv/bin/python tests/test_ksk_design.py

# 真实 MCP
.venv/bin/python tests/test_ksk_mcp.py
.venv/bin/python tests/test_ksk_mcp_video.py

# 3 类素材端到端（promo / interview / narrative）
.venv/bin/python tests/test_ksk_video_e2e.py

# 升级前后对比（真实基线渲染）
.venv/bin/python tests/compare_before_after.py
```

测试媒体由 `tests/make_video_fixtures.py` 用 FFmpeg lavfi 本地合成，无第三方版权素材；
sidecar 只标注 `license_status=owned` 与测试标签，不作为视觉分析结果。

2026-12-10 真实验收（3 类 30s 竖屏，540x960，PyAV 独立探测）：

| 案例 | 工作流 | 时长 | 段/节点 | 技术 QC | Editorial | 交付 |
|---|---|---|---:|---|---:|---|
| 科技产品宣传片 | `wf_20261210234752_84407ee9` | 29.988s | 10/7 | PASS | 93.0 | 是 |
| 人物访谈故事 | `wf_20261210234811_4529f6d2` | 29.821s | 9/7 | PASS | 92.3 | 是 |
| 叙事短片 | `wf_20261210234830_a6f429ae` | 30.021s | 8/6 | PASS | 92.4 | 是 |

证据：`_reports/archive/ACCEPTANCE_20261210.json`、`_reports/archive/ACCEPTANCE_VERIFY_20261210.json`。
成片、联系表、Story Brief、Storyboard、EDL、双层 QC 均在 `.ksk/workspaces/<workflow_id>/`。

---

## 8. 安全边界

- 第三方安装默认 dry-run；需 `--approve`，声明权限的还需 `--allow-permissions`。
- 系统工具不自动 sudo；不修改活动 Trae 配置，除非显式 `--apply`（有备份）。
- 不自动公开发布视频；发布只做 dry-run / 人工批准。
- 报告与日志不写 API Key / Cookie / 密码；只写环境变量名。
- 没有真实执行/产物时，状态只能是 NOT_TESTED / BLOCKED，禁止写 PASS。

---

## 9. 文档

- [AGENTS.md](./AGENTS.md) — 模型/Agent 入口与运行时协议
- [INSTALLATION_GUIDE.md](./INSTALLATION_GUIDE.md) — 新机器安装与 Trae 接入
- [VERIFICATION_RULES.md](./VERIFICATION_RULES.md) — 验收语义与证据规则
- [docs/LOCAL_BACKENDS.md](./docs/LOCAL_BACKENDS.md) — 本地后端与可选适配器（订阅/笔记/文档/飞书/浏览器）
- [adapters/dsh/README.md](./adapters/dsh/README.md) — dsh（DeepSeek Harness）接入
- [CHANGELOG.md](./CHANGELOG.md) — 变更记录（最新 2.9）
- [_reports/archive/PLUGIN_PLATFORM_AUDIT.md](./_reports/archive/PLUGIN_PLATFORM_AUDIT.md) — 升级前审计
- [_reports/archive/PLUGIN_RESEARCH.md](./_reports/archive/PLUGIN_RESEARCH.md) — 外部插件与 DSH 核查
- [_reports/archive/PLUGIN_PLATFORM_2.0_FINAL_REPORT.md](./_reports/archive/PLUGIN_PLATFORM_2.0_FINAL_REPORT.md) — 最终交付报告
