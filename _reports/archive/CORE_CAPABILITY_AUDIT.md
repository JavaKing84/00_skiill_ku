# 四大核心能力资产审计与 huashu-design 恢复报告

- 日期：2026-12-11
- 仓库：`JavaKing84/00_skiill_ku`
- 基线：`develop` @ `913ba2b`
- 范围：Crawler / Video Agent / Design Agent / TechRadar Agent
- 原则：不重写已有可用能力；不伪造缺失技能；排除求职类但不删除历史文件

## 1. 原始资产清单

| 技能 | 原始路径 | 当前路径 | 原始文件数 | 当前文件数 | SKILL.md | 注册表 | Runtime | 测试 | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| Crawler | `01_crawler` | `01_crawler` | 24 | 24 | 有 | `C01`、`crawler.extract_article` | `crawler.extract_article`（subprocess） | `test_crawl_tools.py` | PRESENT |
| Video Agent | `02_video` + `ksk_platform/video` | 同左 | 120 | 120 | 有 | 20 项 video.* | 9 个视频能力 + music/publish/revise | 导演/E2E/60s/授权 A–G | PRESENT |
| Design Agent | `03_design`（旧子仓库） | `03_design/huashu-design` | 未知（本地缺失） | 277 | 有 | `design.huashu_status`、`design.huashu_render_check` | 两个真实入口 | `test_ksk_design.py`、`test_ksk_skill_assets.py` | MOVED（已恢复） |
| TechRadar | `04_techradar` | `04_techradar` | 58 | 58 | 有 | 10 项 techradar/Cxx | 无 runtime | 旧套件依赖 DB | PARTIAL（BLOCKED_DATA） |
| 求职/招聘 | `02_jobsearch` | `02_jobsearch` | 6 | 6 | 按文件保留 | **已移除** | 无 | — | EXCLUDED |
| BOSS 投递 | `07_bossauto` | `07_bossauto` | 17 | 17 | 按文件保留 | **C27 已删除** | 无 | — | EXCLUDED |
| 学习/教育 | `05_school` | 不存在 | 0 | 0 | 无 | 无 | 无 | — | MISSING |

`05_school` 的检查范围：工作区、`git log --all -- 05_school`、`git rev-list --all --objects`、
`~/.trae-cn/skills`、`/home/user/Dev/Projects`（depth 4）、`_backup/`。全部无真实文件，
因此不恢复、不编造。

机器可读清单：`_reports/delivery/SKILL_ASSET_STATUS.json`。

## 2. huashu-design 恢复详情

- 上游：`https://github.com/alchaincyf/huashu-design`
- 版本：**v3.4.2**（tag `v3.4.2`，commit `e1d3a59806`，MIT License）
- 本地原目录：不存在；Git 历史：从未提交（`.gitignore` 曾整体忽略 `/03_design/`）
- `~/.trae-cn/skills/huashu-design/SKILL.md`：不存在
- 恢复方式：按 tag 逐文件拉取**原文件**，未重写 SKILL.md，未合并进巨型文件
- 纳管结果：`03_design/huashu-design/`，277 个文件（含 `UPSTREAM.json`）
  - `SKILL.md`（原版，`version: "3.4.2"`）
  - `LICENSE`（MIT）
  - `scripts/` 64 个、`references/` 47 个、`demos/` 23 个、模板/资产（非媒体）
  - `UPSTREAM.json`：来源、tag、commit、抓取时间、**276 个文件的 SHA256**
- 未纳管：200 个媒体/BGM 文件（约 41.9 MB），因为与代码执行无关且体积过大；
  清单与原因写在 `UPSTREAM.json`，可随时从上游补取
- 上游自身 `package.json` 写的是 3.3.0，而 `SKILL.md` 是 3.4.2；本项目以 SKILL.md/tag 为准，
  不修改上游文件

## 3. 运行时接入

### Design

- `design.huashu_status`：校验 276 个文件哈希、`SKILL.md` 版本、MIT LICENSE；
  实测 `bundle True, files 276`。
- `design.huashu_render_check`：真实 headless Chrome 渲染 + 截图 + 检查
  `<title>`/`lang`/viewport/`img alt`/字号/控制台错误/空白页；好页面 PASS，
  坏页面 FAIL（`missing_title`、`missing_viewport`、`tiny_font`、`blank_render`）。
- Planner：`design` 意图生成 `design_status → design_render` 两步 DAG，经真实
  `WorkflowRunner + CapabilityExecutor` 执行成功。
- 上游 `scripts/design_lint.py` 原样保留；它需要 Playwright，本机未安装，
  报告中标记为 `BLOCKED_OPTIONAL`，不伪造运行结果。

### Crawler / Video / TechRadar

- Crawler 的 `crawler.extract_article` 仍是真实 subprocess 入口；
  `01_crawler/skills/web-scraping/` 文档保留，不合并。
- Video 的 11 步链路、授权台账、发布门禁在 Phase 2 已实测，本轮未重写。
- TechRadar 采集脚本（GitHub/Reddit/StackOverflow/Folo/公共源）保留；
  `techradar.db` 不随仓库分发，相关套件保持 `BLOCKED_DATA`。
  注册表没有把任何 techradar 条目标成“无运行时的 PASS”。

## 4. 注册表变化

| 变化 | 内容 |
|---|---|
| 删除 | `C21`（无 runtime 的旧 Design 条目） |
| 删除 | `design.produce`（BLOCKED 占位） |
| 删除 | `C27`（BOSS 自动投递，产品范围排除） |
| 新增 | `design.huashu_status`（PASS，runtime） |
| 新增 | `design.huashu_render_check`（PASS，runtime） |

结果：49 项能力（含示例插件），23 项 runtime；`registry.validate()` 无错误。
`02_jobsearch`、`07_bossauto` 目录保留，但不进入默认注册表。

## 5. 防丢失机制

- `.gitignore` 删除 `/03_design/` 整体忽略；04 目录不再可能被静默排除。
- `tests/test_ksk_skill_assets.py`：
  - 检查 SKILL.md 存在且版本 3.4.2、LICENSE 存在、276 个哈希一致、文件数 ≥270；
  - `git check-ignore` 必须不命中 03_design；
  - 06 关键脚本存在且 DB 缺失状态如实；
  - 05_school 缺失必须在 `SKILL_ASSET_STATUS.json` 中记录；
  - 注册表不得再出现 `C21/C27/design.produce/boss/jobsearch`；
  - 所有 PASS 的 techradar 条目必须有 runtime。
- `tests/test_ksk_design.py`：真实 Chrome 渲染与 DAG 执行，防止“注册了但跑不起来”。

## 6. 真实测试结果

```text
SUMMARY: PASS=32 PENDING=0 BLOCKED=7 FAIL=0
运行器：tests/run_all.py
报告：_reports/TEST_REPORT_20261211_171532.md（本地生成；_reports 不入库）
BLOCKED 7：skill_sync_check / test_lifecycle / test_triggers / test_quality_review /
           test_dual_channel / test_scenarios / test_zcl_integration
           （缺本地技能同步源、情报库或客户端，未执行断言，不冒充 PASS）
```

专项：

```text
PASS test_ksk_design: 11 checks (bundle/render/DAG)
PASS test_ksk_skill_assets: 26 checks (04 present/05 missing/06 partial/job excluded/registry consistent)
```

## 7. 尚未完成 / 准确路径

| 项 | 状态 | 路径/原因 |
|---|---|---|
| huashu 媒体与 BGM（200 个） | 未纳管 | 见 `03_design/huashu-design/UPSTREAM.json` 的 `skipped_media_files` |
| Playwright 版 `design_lint.py` | BLOCKED_OPTIONAL | 需 `pip install playwright && playwright install chromium` |
| TechRadar 真实库 | BLOCKED_DATA | `04_techradar/data/techradar.db` 缺失；拒绝造伪数据 |
| 学习/教育技能 `05_school` | MISSING | 工作区、Git 历史、本机与备份均无真实文件 |
| Crawler 更多站点适配器 runtime | 未完成 | 目前只有 `crawler.extract_article` 一个真实入口 |
| 四能力组合模板（TechRadar→Crawler→Design→Video） | 未完成 | 仅有 Design 两步 DAG；跨域模板待实现 |

## 8. 结论

- 03_design 已按 v3.4.2 原版恢复并接入真实可执行链路；
- 05_school 确认缺失，未编造；
- 04_techradar 资产完整但数据库外部依赖未解决，状态如实为 PARTIAL/BLOCKED_DATA；
- 求职/招聘能力已从默认注册表移除，历史文件保留；
- 通过自动化测试阻止未来静默删除或忽略旧技能资产。
