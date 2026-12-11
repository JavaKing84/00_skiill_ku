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
| 01 Crawler | `01_crawler/` | `crawler.extract_article`（subprocess）、`crawler.article_json`（全文）、`crawler.site_probe`（适配 profile） | `test_crawl_tools.py`、`test_ksk_cross_agent.py`、`test_ksk_collectors.py` |
| 02 Video | `02_video/` + `ksk_platform/video/` | `video.material_ingest` … `video.publish_check` | `test_ksk_video_*` |
| 03 Design | `03_design/huashu-design/` + `ksk_platform/design.py` | `design.huashu_status`、`design.huashu_render_check`、`design.brief_render` | `test_ksk_design.py`、`test_ksk_cross_agent.py` |
| 04 TechRadar | `04_techradar/` + `ksk_platform/techradar.py` | `techradar.init_db`、`techradar.ingest`、`techradar.collect_github`、`techradar.query` | `test_techradar.py`、`test_ksk_agents.py`、`test_ksk_collectors.py` |

## 3. 跨 Agent DAG

`planner` 已内置一条真实的跨 Agent 链路：

```text
01_crawler.crawler.article_json
        │  article（$ref）
        ▼
03_design.design.brief_render
        │  brief.html
        ▼
headless Chrome 截图 + 结构/视觉事实检查
```

对应目标语句示例：`抓取并生成网页简报`。测试 `tests/test_ksk_cross_agent.py`
用本地 HTML 走完整 `Planner → TaskStore → WorkflowRunner → Executor`，断言正文确实
从 Crawler 节点传给 Design 节点，而不是各节点自循环。

## 4. TechRadar 数据路径

- 默认数据库：`04_techradar/data/techradar.db`（`*.db` 不入库）
- 初始化：`techradar.init_db` 使用 `_shared/skillkit/inteldb.py` 建库/迁移并跑
  `PRAGMA integrity_check`
- 持久化：`techradar.ingest` 要求真实 URL/标题，返回 `inserted`/`duplicate` 与 `entry_id`
- 真实采集脚本仍在 `04_techradar/scripts/`（GitHub/Reddit/StackOverflow/Folo 等），
  运行前需初始化数据库并配置来源；未联网时如实标记 BLOCKED，不伪造情报
- 已封装真实 GitHub 公开仓库采集：`techradar.collect_github`（Search API，已实测 1 条）

## 5. 报告与证据

- 迁移与清理：`_reports/MIGRATION_REPORT.md`、`_reports/DIRECTORY_CLEANUP_REPORT.md`
- 最终目录树：`_reports/FINAL_DIRECTORY_TREE.md`
- 删除清单：`_reports/REMOVED_ASSETS.json`
- 测试：`_reports/FINAL_TEST_REPORT.md`（由 `tests/run_all.py` 生成明细）
- 历史归档：`_reports/archive/`（审计）与 `_reports/delivery/`（交付文档）
