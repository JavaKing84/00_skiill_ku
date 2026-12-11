# 最终目录树（2.5）

- 日期：2026-12-11
- 根目录：`/home/user/Dev/Projects/pyproject/00_skill_ku`
- 生成命令：`tree -L 2 -I '.git|.venv|.ksk|__pycache__|_logs|node_modules|.pytest_cache' --dirsfirst`

## 1. 一级结构

```text
00_skill_ku/
├── ksk_platform/      统一调度平台
├── 01_crawler/        Crawler Agent
├── 02_video/          Video Agent
├── 03_design/         Design Agent
│   └── huashu-design/
├── 04_techradar/      TechRadar Agent
├── adapters/          外部数据源与工具适配
├── ksk_plugins/       插件集成与扩展
├── tests/             测试
├── docs/              项目文档
├── config/            配置
├── _reports/          审计与交付报告
└── README.md
```

## 2. 两层目录树

```text
.
├── 01_crawler
│   ├── reports
│   ├── scripts
│   ├── skills
│   ├── CLI_REFERENCE.md
│   ├── README.md
│   └── SKILL.md
├── 02_video
│   ├── adapters
│   ├── aitoearn
│   ├── assets
│   ├── examples
│   ├── generative
│   ├── material-sourcing-crawler
│   ├── _reports
│   ├── scripts
│   ├── CLI_REFERENCE.md
│   ├── prompt_template_full.txt
│   ├── requirements.txt
│   ├── SKILL.md
│   └── tech_radar.md
├── 03_design
│   └── huashu-design
├── 04_techradar
│   ├── data
│   ├── _reports
│   ├── scripts
│   ├── CLI_REFERENCE.md
│   ├── README_MAINTENANCE.md
│   └── SKILL.md
├── adapters
│   ├── claude-code
│   ├── generic-agent
│   ├── loomi
│   ├── trae
│   └── workbuddy
├── config
│   ├── agents.yaml
│   └── crawler_sites.yaml
├── docs
│   └── ARCHITECTURE.md
├── ksk_platform
│   ├── agent
│   ├── config
│   ├── video
│   ├── agents.py
│   ├── browser.py
│   ├── cli.py
│   ├── config.py
│   ├── crawler.py
│   ├── dag.py
│   ├── design.py
│   ├── executor.py
│   ├── __init__.py
│   ├── licensing.py
│   ├── mcp_server.py
│   ├── orchestrator.py
│   ├── planner.py
│   ├── plugin_manager.py
│   ├── plugins.py
│   ├── registry.py
│   ├── router.py
│   ├── sandbox.py
│   ├── state.py
│   ├── techradar.py
│   ├── techradar_collectors.py
│   └── webui.py
├── ksk_plugins
│   ├── demo_text_stats
│   └── __init__.py
├── mcp
│   ├── manifest.json
│   └── trae_mcp_candidate.json
├── _reports
│   ├── archive
│   ├── delivery
│   ├── video_comparison
│   ├── DIRECTORY_CLEANUP_REPORT.md
│   ├── FINAL_DIRECTORY_TREE.md
│   ├── FINAL_TEST_REPORT.md
│   ├── MIGRATION_REPORT.md
│   ├── REMOVED_ASSETS.json
│   ├── secret_audit.md
│   └── TEST_REPORT_20261211_182517.(md|json)
├── scripts
├── _shared
├── skills
│   ├── crawler
│   ├── data
│   ├── meta
│   └── video
├── tests
├── AGENTS.md
├── CAPABILITY_REGISTRY.yaml
├── CHANGELOG.md
├── INSTALLATION_GUIDE.md
├── package.json
├── plugin_manifest.json
├── README.md
├── requirements.txt
├── skills.json
└── VERIFICATION_RULES.md
```

（`tests/` 内 45 个测试文件未逐项展开；完整列表见仓库本身或 `tree -L 2` 输出。）

## 3. 结构校验

| 校验 | 结果 |
|---|---|
| 一级业务 Agent 目录 | 仅 `01_crawler`、`02_video`、`03_design`、`04_techradar` |
| 连续编号 | `01 → 02 → 03 → 04`，无断层 |
| 旧目录残留 | `03_video`、`04_design`、`06_techradar`、`02_jobsearch`、`07_bossauto`、`_interview_prep`、`00_library_architect`、`_backup` 均不存在 |
| 平台目录 | `ksk_platform/` 独立于四个 Agent |
| 公共扩展层 | `adapters/`、`ksk_plugins/` 保留 |
| 报告目录 | `_reports/` 含本轮五份报告 + 历史归档 |
| 文档/配置 | `docs/ARCHITECTURE.md`、`config/agents.yaml` 存在 |
| 自动断言 | `tests/test_ksk_agents.py`、`tests/test_ksk_skill_assets.py` |

## 4. 文件计数

| 目录 | 文件数 |
|---|---:|
| `01_crawler/` | 24 |
| `02_video/` | 120 |
| `03_design/` | 277 |
| `04_techradar/` | 58（另有本地 `data/techradar.db`，不入库） |
| `_reports/archive/` | 18（含 60s 运行证据） |
| `_reports/delivery/` | 27 |

迁移前后四个 Agent 的文件数完全一致。
