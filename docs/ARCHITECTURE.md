# 00_skill_ku 2.5 架构说明

## 1. 目录标准

```text
00_skill_ku/
├── ksk_platform/     统一调度平台（Planner/DAG/Executor/State/Router/MCP）
├── 01_crawler/       Crawler Agent
├── 02_video/         Video Agent
├── 03_design/        Design Agent（huashu-design v3.4.2 原样纳管）
├── 04_techradar/     TechRadar Agent
├── adapters/         外部数据源与客户端适配
├── ksk_plugins/      插件扩展
├── tests/            回归测试与端到端测试
├── docs/             架构与使用文档
├── config/           运行配置（agents.yaml 等）
├── _reports/         审计、迁移与测试报告（archive/ 为历史归档）
└── README.md
```

四个业务 Agent 连续编号 `01`–`04`，不允许断层；`config/agents.yaml` 是拓扑清单，
`ksk agents` 会用实时文件系统与能力注册表校验它。

## 2. 平台与 Agent 的边界

`ksk_platform` 只负责：

- 意图识别（`planner.detect_intent`）
- 计划与 DAG（`planner.build_plan`）
- 任务调度、重试、暂停/恢复（`orchestrator.py`、`dag.py`）
- 状态持久化（SQLite，`state.py`）
- 能力发现与校验（`registry.py`）
- 模型路由、预算与降级（`router.py`）
- MCP / CLI / Web 控制台入口

Agent 自己负责专业实现：

| Agent | 目录 | 运行入口示例 | 测试 |
|---|---|---|---|
| 01 Crawler | `01_crawler/` + `ksk_platform/stealth/` | `crawler.extract_article`、`crawler.article_json`、`crawler.site_probe`、`crawler.spa_render`、`crawler.extract_any`、`crawler.stealth_fetch`、`crawler.stealth_status` | `test_crawl_tools.py`、`test_ksk_browser.py`、`test_ksk_stealth.py`、`test_ksk_cross_agent.py` |
| 02 Video | `02_video/` + `ksk_platform/video/` | `video.material_ingest` … `video.publish_check`、`video.plan_from_brief` | `test_ksk_video_*`、`test_ksk_research_video.py` |
| 03 Design | `03_design/huashu-design/` + `ksk_platform/design.py` | `design.huashu_status`、`design.huashu_render_check`、`design.brief_render` | `test_ksk_design.py`、`test_ksk_cross_agent.py` |
| 04 TechRadar | `04_techradar/` + `ksk_platform/techradar.py` | `techradar.init_db`、`techradar.ingest`、`techradar.query`、5 个 source collector | `test_techradar.py`、`test_ksk_agents.py`、`test_ksk_collectors.py`、`test_ksk_techradar_db.py` |

## 3. 跨 Agent DAG

两条真实链路：

```text
A) 01 Crawler --> 03 Design
crawler.article_json --$ref--> design.brief_render --> Chrome PASS

B) 04 TechRadar --> 01 Crawler --> 03 Design --> 02 Video
techradar.collect_github --top_url--> crawler.extract_any
    --article--> design.brief_render --brief--> video.plan_from_brief (PLAN_ONLY)
```

- `tests/test_ksk_cross_agent.py` 验证 A 链。
- `tests/test_ksk_research_video.py` 验证 B 链，断言 Video 只产出 `plan_only=True`，
  不渲染、不发布、不伪造成片。
- 两条链路都走真实 `Planner → TaskStore → WorkflowRunner → Executor`。

## 3.1 Crawler：SSR / SPA / 验证码

```text
URL -> crawler.site_probe
  SSR/静态 -> crawler.article_json
  SPA      -> crawler.spa_render（Chrome --dump-dom + virtual-time-budget）
  验证码    -> CapabilityBlocked(NEEDS_HUMAN)，不绕过
```

- `ksk_platform/browser.py` 使用本机 Chrome，不引入 Playwright/Selenium。
- `ksk_platform/stealth/` 是**可选增强层**：`engines`（CloakBrowser/patchright/Camoufox/Playwright 降级链）
  + `challenge`（10 类人机验证纯正则识别）+ `solvers`（官方打码 API / 本地点击 / 人工接管）+ `runner`（编排与复检）。
  默认 `KSK_STEALTH=auto`：本机没装内核也没配 key 时行为与旧版一致（`NEEDS_HUMAN`），装了才升级——
  避免"看起来在解决问题"的空转。账本 `.ksk/stealth/attempts.jsonl` 只记 host 级 URL，不记 token/query。
- 超时杀进程组、临时 profile 必删、空 DOM/浏览器异常分别报错。
- 统一入口 `crawler.extract_any` 返回 `kind/status/chars`；空正文 `status=EMPTY`。

## 4. TechRadar 数据路径

- 默认数据库：`04_techradar/data/techradar.db`（`*.db` 不入库）
- 初始化：`ksk techradar init` / `techradar.init_db`，建表、迁移、`PRAGMA integrity_check`，
  并登记 15 个公开源到 `source_registry`
- 状态：`ksk techradar check|stats`，输出 entries/bytes/integrity/schema_version
- 检索：`techradar.query` 使用 FTS5，缺表时降级 LIKE；零命中如实返回
- 采集：统一能力 `techradar.collect_github`、`collect_github_issues`、
  `collect_stackoverflow`、`collect_reddit`、`collect_folo`
  - GitHub/SO 零凭证可用；Reddit 需 `REDDIT_CLIENT_ID/SECRET`；
    Folo 需 `FOLO_SESSION_TOKEN`
  - 无凭据抛 `CREDENTIAL_MISSING`，401 抛 `AUTH_FAILED`，429 抛 `RATE_LIMITED`
  - 统一记录字段与 `IntelDB` 去重，`origin_source` 保留真实来源
- 真实子系统：`04_techradar/scripts/` 仍保留批量采集/生命周期/调度脚本

## 5. 报告与证据

- 迁移与清理：`_reports/MIGRATION_REPORT.md`、`_reports/DIRECTORY_CLEANUP_REPORT.md`
- 最终目录树：`_reports/FINAL_DIRECTORY_TREE.md`
- 删除清单：`_reports/REMOVED_ASSETS.json`
- 测试：`_reports/FINAL_TEST_REPORT.md`（由 `tests/run_all.py` 生成明细）
- 历史归档：`_reports/archive/`（审计）与 `_reports/delivery/`（交付文档）
