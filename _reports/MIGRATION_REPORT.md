# 目录迁移报告（2.5）

- 日期：2026-12-11
- 仓库：`/home/user/Dev/Projects/pyproject/00_skill_ku`
- 分支：`develop`
- 起始提交：`3151e79`（迁移前，工作区干净）
- 本轮不推送远端（按要求）

## 1. 重命名映射

| 旧路径 | 新路径 | 文件数 | 方式 |
|---|---|---:|---|
| `01_crawler/` | `01_crawler/` | 24 | 不变 |
| `03_video/` | `02_video/` | 120 | `git mv` |
| `04_design/` | `03_design/` | 277 | `git mv` |
| `06_techradar/` | `04_techradar/` | 58 | `git mv` |
| `00_library_architect/` | `skills/meta/library-architect/` | 5 | `git mv`（通用方法论保留） |
| `AUDIT_REPORTS/` | `_reports/archive/` | 18 | `git mv` |
| `DELIVERY/` | `_reports/delivery/` | 27 | `git mv` |

四个业务 Agent 目录连续编号 `01`–`04`；`config/agents.yaml` 固化该拓扑，
`ksk_platform/agents.py` 用实时文件系统 + 能力注册表校验。

## 2. 同步修复的引用面

| 类别 | 处理 |
|---|---|
| Python 路径常量 | `ksk_platform/config.py`（VIDEO_SCRIPTS）、`design.py`（BUNDLE）、`video/pipeline.py`（BGM_LICENSES）、`video/render.py`/`storyboard.py`（注释与路径） |
| Registry | `CAPABILITY_REGISTRY.yaml` 的 entrypoint、preferred_impl、install/verify 文案全部更新 |
| Planner | 设计/爬虫/视频/情报域不变；新增 `brief` 跨 Agent 域 |
| Runtime 加载 | 注册表 53 项、27 项 runtime 可加载；`ksk agents` 返回四个 Agent |
| 测试 | 13 个测试文件中的路径更新；`test_ksk_video_60s` 证据改落 `_reports/archive/` |
| 配置 | `plugin_manifest.json` 技能清单、`.gitignore`、`config/agents.yaml` |
| 文档 | README、AGENTS、INSTALLATION_GUIDE、VERIFICATION_RULES、CHANGELOG、`docs/ARCHITECTURE.md` |
| 报告 | `_reports/archive/`、`_reports/delivery/` 内部互链同步更新 |
| CI/CD | `.github/workflows/ci.yml` 未硬编码业务目录，无需改动；全量测试仍由 `tests/run_all.py` 驱动 |

批量替换共涉及 94 个文件（业务目录名）与 18 个文件（报告目录名）。

## 3. 稳定性判断（未盲目修改的标识）

- **能力 ID**：`crawler.*`、`video.*`、`design.*`、`techradar.*` 及 `Cxx` 旧 ID 全部保持不变。
- **MCP 工具名**：15 个工具名保持不变。
- **技能 slug**：`skills/video/03-video-pipeline/` 保留原 slug，仅更新其内部路径引用，
  避免已安装客户端找不到技能入口。
- **数据库 schema / 表名 / 字段**：未因目录改名而修改。
- **外部接口**：GitHub/Reddit/StackOverflow 等采集接口参数未改。

## 4. 新增运行时（本轮长期任务的一部分）

| 能力 | 作用 | 测试 |
|---|---|---|
| `crawler.article_json` | 返回完整正文，供下游 Agent 消费 | `test_ksk_cross_agent.py` |
| `crawler.site_probe` | SSR/SPA/拦截探测 + 适配 profile 选择 | `test_ksk_collectors.py` |
| `design.brief_render` | 正文 → HTML 简报 → 真实 Chrome 校验 | `test_ksk_cross_agent.py` |
| `techradar.init_db` | 真实 SQLite 建库/迁移 + integrity_check | `test_ksk_agents.py` |
| `techradar.ingest` | 真实来源条目持久化 + 去重 | `test_ksk_agents.py` |
| `techradar.collect_github` | GitHub Search API 公开仓库采集 | `test_ksk_collectors.py` + 真实 API 实跑 |

跨 Agent DAG：`crawl_article → design_brief`，正文通过 `$ref: crawl_article` 传递，
由 `tests/test_ksk_cross_agent.py` 走真实 `Planner → TaskStore → WorkflowRunner → Executor` 验证。

## 5. 残余引用扫描

- 运行时 / 配置 / 测试 / 当前文档：无失效旧路径。
- 测试中保留的旧名仅用于**断言旧目录已删除**（`test_ksk_skill_assets.py`）。
- `CHANGELOG.md` 历史条目保留旧目录名，属于版本历史记录，不代表当前路径。
- `_reports/secret_audit.md` 为历史扫描证据，保留原样。
- `REMOVED_ASSETS.json` / `SKILL_ASSET_STATUS.json` 显式记录 `original_path`，属于迁移档案。

## 6. 2.6 闭环补充（2026-12-11）

在目录迁移基础上继续完成：

- TechRadar 默认库真实初始化（schema v4），`ksk techradar init|check|stats|collect`。
- 5 个采集器进入 Registry/Runtime：GitHub 仓库、GitHub Issues、Stack Overflow、
  Reddit OAuth、Folo；统一记录与错误分类。
- Crawler 增加 `crawler.spa_render` / `crawler.extract_any`，使用 Chrome dump-dom。
- Video 增加 `video.plan_from_brief`，打通四 Agent DAG。
- 原 7 个 BLOCKED 全部转 PASS；全量 46 套件 FAIL=0。

验证入口：

```bash
.venv/bin/python tests/test_ksk_agents.py
.venv/bin/python tests/test_ksk_browser.py
.venv/bin/python tests/test_ksk_techradar_db.py
.venv/bin/python tests/test_ksk_collectors.py
.venv/bin/python tests/test_ksk_research_video.py
.venv/bin/python tests/test_ksk_capability_ledger.py
.venv/bin/python tests/run_all.py
```

