# 最终测试报告（2.5 目录重组后）

- 日期：2026-12-11
- 运行器：`tests/run_all.py`
- 原始报告：`_reports/TEST_REPORT_20261211_182517.md`
- 日志：`_logs/test_run_20261211_182517/`

## 1. 总览

```text
SUMMARY: PASS=35 PENDING=0 BLOCKED=7 FAIL=0
```

`PASS` = 真实执行且断言通过；`BLOCKED` = 缺本地数据/客户端，未执行断言；
`FAIL` = 代码或断言失败。本轮 **0 FAIL**。

## 2. 分套件结果

| 套件 | 状态 | 耗时(s) | 说明 |
|---|---|---:|---|
| `skill_sync_check.py` | BLOCKED | 0.0 | 客户端 Skill 壳与全局规则未安装（安装态） |
| `test_skillkit_contract.py` | PASS | 0.0 | 共享 skillkit 契约 |
| `test_techradar.py` | PASS | 0.1 | 情报结构/脚本静态检查 |
| `test_registry.py` | PASS | 0.1 | 52 条 YAML 能力字段/状态/适配文档 |
| `test_lifecycle.py` | BLOCKED | 0.1 | 缺真实 `techradar.db` |
| `test_triggers.py` | BLOCKED | 0.1 | 缺客户端路由规则 |
| `test_crawl_tools.py` | PASS | 0.4 | 页面分类/三引擎/CLI 落盘 |
| `test_video_pipeline.py` | PASS | 3.2 | 参考分析/好片坏片/dry-run |
| `test_remediation.py` | PASS | 65.9 | 规则/同步/FTS/生命周期/渲染/BGM 闸门 |
| `test_quality_review.py` | BLOCKED | 0.2 | 缺真实 `techradar.db` |
| `test_dual_channel.py` | BLOCKED | 0.0 | 缺真实库/客户端 |
| `test_scenarios.py` | BLOCKED | 0.1 | 缺真实库 |
| `test_zcl_integration.py` | BLOCKED | 0.1 | 缺外部客户端 |
| `test_ksk_state.py` | PASS | 0.1 | 持久化/重启/审批 |
| `test_ksk_dag.py` | PASS | 2.7 | 并发/依赖/重试/超时/恢复 |
| `test_ksk_registry.py` | PASS | 0.4 | 53 能力（含插件）/27 runtime |
| `test_ksk_intent.py` | PASS | 0.2 | 四域识别/11 步视频 DAG/brief 两步 |
| `test_ksk_router.py` | PASS | 0.6 | 假 provider/费用/缓存/降级 |
| `test_ksk_plugin_manager.py` | PASS | 0.1 | 权限/dry-run/锁定 |
| `test_ksk_video_director.py` | PASS | 0.1 | Story/选镜/EDL/门禁 |
| `test_ksk_licensing.py` | PASS | 0.7 | 45 项授权与发布门禁 |
| `test_ksk_license_degrade.py` | PASS | 108.2 | 授权降级/阻断 |
| `test_ksk_college_models.py` | PASS | 0.9 | 学院模型矩阵 |
| `test_ksk_plugin_sdk.py` | PASS | 0.5 | 插件 SDK |
| `test_ksk_webui.py` | PASS | 0.6 | 控制台 |
| `test_ksk_partial.py` | PASS | 0.1 | PARTIAL 状态语义 |
| `test_ksk_agent_tools.py` | PASS | 0.1 | Agent 工具 |
| `test_ksk_agent_runtime.py` | PASS | 0.4 | Agent Runtime |
| `test_ksk_agent_control.py` | PASS | 3.2 | 审批/取消/超时 |
| `test_ksk_sandbox.py` | PASS | 1.8 | bwrap 沙箱 |
| `test_ksk_video_semantics.py` | PASS | 1.2 | 视觉语义/UNKNOWN |
| `test_ksk_subtitles.py` | PASS | 0.8 | CJK 字幕真实渲染 |
| `test_ksk_console.py` | PASS | 2.0 | 控制台鉴权/取消/审批 |
| `test_ksk_design.py` | PASS | 1.5 | 11 项：哈希/版本/Chrome/DAG |
| `test_ksk_skill_assets.py` | PASS | 0.3 | 41 项：四目录/05 MISSING/注册表 |
| `test_ksk_agents.py` | PASS | 0.4 | 23 项：拓扑/运行时/TechRadar DB |
| `test_ksk_cross_agent.py` | PASS | 0.9 | 9 项：01→03 跨 Agent DAG |
| `test_ksk_collectors.py` | PASS | 1.1 | 7 项：站点 SSR/SPA/stop + GitHub 采集/去重 |
| `test_ksk_video_60s.py` | PASS | 51.5 | 60 秒真实出片 + QC |
| `test_ksk_mcp.py` | PASS | 0.4 | 真实 stdio JSON-RPC |
| `test_ksk_mcp_video.py` | PASS | 15.2 | MCP 视频工具 |
| `test_ksk_video_e2e.py` | PASS | 51.9 | 3 类素材 E2E |

## 3. 七个 BLOCKED 的准确原因

| 套件 | 原因 |
|---|---|
| `skill_sync_check.py` | 未安装 `~/.trae-cn/skills` 客户端壳与 user_rules |
| `test_triggers.py` | 未安装客户端路由规则 |
| `test_lifecycle.py` / `test_quality_review.py` | 缺真实 `04_techradar/data/techradar.db` |
| `test_dual_channel.py` / `test_scenarios.py` / `test_zcl_integration.py` | 缺真实情报库或外部客户端 |

这些套件未执行断言，不记为 PASS；可用 `techradar.init_db` 初始化数据库、安装客户端壳后重跑。

## 4. 本轮验收点对应证据

| 验收点 | 证据 |
|---|---|
| 一级 Agent 目录只有四个 | `test_ksk_agents.py`：`numbered_dirs == 01_crawler/02_video/03_design/04_techradar` |
| 四大 Agent Runtime 正常 | 同一测试：01=2、02=12、03=3、04=3 个可执行能力 |
| Design 哈希/版本 | `test_ksk_design.py`：276 文件、v3.4.2、MIT |
| Video 导演链/授权门禁 | `test_ksk_video_director.py`、`test_ksk_licensing.py`、`test_ksk_video_e2e.py` |
| Crawler 原功能 | `test_crawl_tools.py` + `test_ksk_cross_agent.py` |
| TechRadar DB 路径正确 | `test_ksk_agents.py`：`04_techradar/data/techradar.db`，临时库 integrity ok |
| TechRadar 真实采集 | `test_ksk_collectors.py` + 真实 GitHub API 1 条（见 `_reports/delivery/TECHRADAR_COLLECTION.md`） |
| Planner 识别四 Agent | `test_ksk_agents.py`：crawler/video/design/techradar 四域 |
| DAG 跨 Agent 传数据 | `test_ksk_cross_agent.py`：`crawl_article → design_brief`，正文 1017 字经 `$ref` 传递 |
| 测试未被跳过/放宽 | 本轮 PASS 35（上一轮 32），新增 3 套真实测试；BLOCKED 均为外部数据/客户端缺失 |
| 无求职默认注册 | `test_ksk_skill_assets.py`：注册表无 C21/C27/jobsearch/boss |
| 无失效旧路径 | 见 `MIGRATION_REPORT.md` 第 5 节残余扫描 |
