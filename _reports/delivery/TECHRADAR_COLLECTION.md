# TechRadar 数据库与真实采集证据

- 日期：2026-12-11
- 能力：`techradar.init_db`、`techradar.ingest`、`techradar.collect_github`
- 默认库：`04_techradar/data/techradar.db`（`*.db` 不入库）

## 1. 数据库初始化

`techradar.init_db` 使用 `_shared/skillkit/inteldb.py` 建表/迁移，并执行
`PRAGMA integrity_check`。临时库实测：

```text
integrity = ok
tables    = analysis_runs, article_bodies, entries, entry_tags, insights,
            job_runs, projects, relations, schema_meta, snapshots, sources, tags
```

默认库路径由 `KSK_TECHRADAR_DB` 可覆盖，未设置时固定为
`04_techradar/data/techradar.db`。

## 2. 真实 GitHub 采集

2026-12-11 实跑（GitHub Search API，公开仓库）：

```text
query    = "mcp agent"
api      = https://api.github.com/search/repositories?q=mcp%20agent&sort=stars&order=desc&per_page=1
fetched  = 1
inserted = 1
entries  = 1
```

说明：

- 采集结果写入临时库，用于验证真实网络路径；默认库需在本地显式初始化后才会生成。
- `GITHUB_TOKEN` / `GH_TOKEN` 仅从环境读取；报告只记录 API URL 与计数，不写 token。
- 网络不可达时能力抛错并如实返回，不生成伪条目。

## 3. 本地适配器测试

`tests/test_ksk_collectors.py` 使用 localhost HTTP 服务验证：

| 场景 | 结果 |
|---|---|
| SSR 页面 | `render_layer=ssr`，选择 `ssr` 适配器 |
| SPA 空壳 | `render_layer=spa-shell`，选择 `spa` 适配器 |
| 验证码页 | 选择 `stop`，不绕过 |
| GitHub Search JSON | 2 条入库，第二次运行 2 条去重 |

## 4. 尚未完成

- 默认库尚未随仓库分发（`.gitignore` 排除 `*.db`），需本地运行 `techradar.init_db`。
- GitHub Issues / Reddit / StackOverflow / Folo 采集仍走 `04_techradar/scripts/` 原脚本，
  未全部封装为注册表能力；本轮先打通 GitHub 公开仓库这一条真实路径。
- 采集频率、来源白名单与长期调度仍由 `04_techradar/scripts/scheduler.py` 管理。
