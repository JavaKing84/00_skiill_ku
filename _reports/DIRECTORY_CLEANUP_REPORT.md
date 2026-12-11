# 目录清理报告（2.5）

- 日期：2026-12-11
- 原则：先核对依赖，再删除；Git 历史保留，工作区不保留历史备份。

## 1. 删除清单

| 目录 | 文件数 | 字节数 | 原因 |
|---|---:|---:|---|
| `02_jobsearch/` | 6 | 40,702 | 求职域退出产品范围 |
| `07_bossauto/` | 17 | 172,254 | BOSS 自动投递退出产品范围 |
| `_interview_prep/` | 8 | 37,332 | 面试准备资料，非四大 Agent |
| `_backup/lifecycle/` | 30 | 1,868,587 | 旧生命周期备份，运行时备份已迁移到 `.ksk/backups/` |

逐文件路径、大小与 SHA256 见 [`REMOVED_ASSETS.json`](./REMOVED_ASSETS.json)。
这些文件仍可从 Git 历史（`3151e79` 及更早提交）恢复。

## 2. 迁移而非删除

| 旧目录 | 新位置 | 文件数 | 说明 |
|---|---|---:|---|
| `00_library_architect/` | `skills/meta/library-architect/` | 5 | 通用技能库架构方法论，保留为技能资产 |

## 3. 删除前依赖核对

- `grep -rn "jobsearch|bossauto|interview_prep|library_architect" --include=*.py --include=*.yaml --include=*.json`
  仅命中 `ksk_platform/planner.py` 的求职域关键词与拒绝分支。
- 已从 `planner.py` 删除 `jobsearch`/`boss` 域信号与分支；求职请求现在落入 `generic`，
  不生成计划。
- `CAPABILITY_REGISTRY.yaml` 无 `C27`、无 boss/jobsearch 域；`test_ksk_skill_assets.py`
  持续断言这一点。
- `00_library_architect` 无代码 import；迁移后旧目录为空并删除。
- `_backup` 仅被 `04_techradar/scripts/lifecycle_run.py` 使用；已改为
  `KSK_RUNTIME_DIR/backups/lifecycle`（默认 `.ksk/backups/lifecycle`），
  `test_quality_review.py` 同步更新。

## 4. 忽略规则清理

`.gitignore` 删除：

- `/05_school/`
- `/02_jobsearch/job_radar/`
- `/_interview_prep/repos|build|cache/`
- `/07_bossauto/assets/`
- `/_interview_prep/content/`、`/_interview_prep/EXECUTION_REPORT.md`
- 顶层 `_backup/`（运行时备份改由 `.ksk/` 承载）

新增：

- `!/_reports/archive/`、`!/_reports/delivery/`
- 五份交付报告的显式白名单

## 5. 最终一级目录

```text
01_crawler  02_video  03_design  04_techradar
adapters  config  docs  ksk_platform  ksk_plugins  tests
_reports  _shared  skills  scripts  mcp  _logs
```

业务 Agent 目录只有四个且连续编号；其余为平台、公共扩展层与交付基础设施。

## 6. 清理后验证

- `ksk agents`：四个 Agent 目录/技能/runtime 全部加载。
- `03_design`：276 个哈希文件校验通过，SKILL.md 3.4.2，MIT LICENSE 存在。
- `02_video`：导演链 11 步与授权/发布门禁测试通过。
- `01_crawler`：`extract_article` CLI、`crawler.article_json` 与 `crawler.site_probe`
  均通过（SSR/SPA/验证码三态）。
- `04_techradar`：默认 DB 路径正确并已本地初始化（15 条真实条目、integrity ok；
  `*.db` 仍不入库）；`init_db`/`ingest`/`query` 与 5 个采集器通过测试。
- 全量测试结果见 [`FINAL_TEST_REPORT.md`](./FINAL_TEST_REPORT.md)。
