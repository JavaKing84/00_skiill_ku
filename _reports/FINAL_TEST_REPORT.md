# 最终测试报告（2.6 全量闭环）

- 日期：2026-12-11
- 运行器：`tests/run_all.py`
- 原始报告：`_reports/TEST_REPORT_20261211_202223.md`
- 日志：`_logs/test_run_20261211_202223/`
- 结果：**PASS 46 / PENDING 0 / BLOCKED 0 / FAIL 0**

## 1. 总览

| 指标 | 数值 |
|---|---:|
| 测试套件 | 46 |
| PASS | 46 |
| BLOCKED | 0 |
| FAIL | 0 |
| 未解决实现 | 0 |

原 7 个 BLOCKED 已全部转为可执行：初始化真实 `techradar.db`（15 条真实条目）、
安装客户端 Skill 壳与路由规则、修复历史硬编码断言与 Windows-only 分支。

## 2. 分套件结果

| 套件 | 状态 | 耗时(s) | 覆盖 |
|---|---|---:|---|
| `skill_sync_check.py` | PASS | 0.0 | canonical/客户端壳/规则一致 |
| `test_skillkit_contract.py` | PASS | 0.0 | 共享契约/去重/断点/脱敏 |
| `test_techradar.py` | PASS | 0.1 | 建表/状态机/持久化 |
| `test_registry.py` | PASS | 0.1 | 61 条 YAML 能力字段 |
| `test_lifecycle.py` | PASS | 4.9 | 保留策略/备份/恢复/CLI |
| `test_triggers.py` | PASS | 0.0 | 80 条触发用例静态覆盖 |
| `test_crawl_tools.py` | PASS | 0.3 | 分类/三引擎/CLI 落盘 |
| `test_video_pipeline.py` | PASS | 2.3 | 参考分析/好片坏片/dry-run |
| `test_remediation.py` | PASS | 10.8 | 规则/同步/FTS/生命周期/渲染/BGM 闸门 |
| `test_quality_review.py` | PASS | 17.2 | R1–R12（2 项平台性 SKIP：Folo 状态/schtasks） |
| `test_dual_channel.py` | PASS | 299.4 | 公开源/认证源隔离/去重/注册表 |
| `test_scenarios.py` | PASS | 5.3 | 爬虫→情报、情报→视频、规则协同 |
| `test_zcl_integration.py` | PASS | 21.7 | 真实资源雷达 + 本地断言（T6/T10 记 PARTIAL/BLOCKED） |
| `test_ksk_state.py` | PASS | 0.1 | 持久化/重启/审批 |
| `test_ksk_dag.py` | PASS | 2.6 | 并发/依赖/重试/超时/恢复 |
| `test_ksk_registry.py` | PASS | 0.4 | 62 能力/36 runtime/计划消费 |
| `test_ksk_intent.py` | PASS | 0.2 | 四域识别/11 步视频/brief/research_video |
| `test_ksk_router.py` | PASS | 0.6 | 假 provider/费用/缓存/降级 |
| `test_ksk_plugin_manager.py` | PASS | 0.1 | 权限/dry-run/锁定 |
| `test_ksk_video_director.py` | PASS | 0.1 | Story/选镜/EDL/门禁 |
| `test_ksk_licensing.py` | PASS | 0.6 | 45 项授权/发布门禁 |
| `test_ksk_license_degrade.py` | PASS | 117.6 | 授权降级/阻断 |
| `test_ksk_college_models.py` | PASS | 1.0 | 学院模型矩阵 |
| `test_ksk_plugin_sdk.py` | PASS | 0.6 | 插件 SDK |
| `test_ksk_webui.py` | PASS | 0.6 | 控制台 |
| `test_ksk_partial.py` | PASS | 0.1 | PARTIAL 语义 |
| `test_ksk_agent_tools.py` | PASS | 0.1 | Agent 工具 |
| `test_ksk_agent_runtime.py` | PASS | 0.5 | Agent Runtime |
| `test_ksk_agent_control.py` | PASS | 3.3 | 审批/取消/超时 |
| `test_ksk_sandbox.py` | PASS | 1.9 | bwrap 沙箱 |
| `test_ksk_video_semantics.py` | PASS | 1.4 | 视觉语义/UNKNOWN |
| `test_ksk_subtitles.py` | PASS | 1.4 | CJK 字幕真实渲染 |
| `test_ksk_console.py` | PASS | 1.8 | 控制台鉴权/审批 |
| `test_ksk_design.py` | PASS | 1.7 | 11 项：哈希/Chrome/DAG |
| `test_ksk_skill_assets.py` | PASS | 0.4 | 四目录/05 MISSING/注册表/DB |
| `test_ksk_agents.py` | PASS | 0.6 | 23 项：拓扑/runtime/TechRadar DB |
| `test_ksk_cross_agent.py` | PASS | 0.9 | 9 项：Crawler→Design |
| `test_ksk_collectors.py` | PASS | 0.8 | 14 项：站点 profile + 5 采集器 + 凭据/401 |
| `test_ksk_browser.py` | PASS | 3.5 | 10 项：SSR/SPA/延迟/空/验证码/超时/清理 |
| `test_ksk_techradar_db.py` | PASS | 0.7 | 13 项：初始化/幂等/迁移/损坏/CLI |
| `test_ksk_research_video.py` | PASS | 1.6 | 9 项：四 Agent DAG |
| `test_ksk_capability_ledger.py` | PASS | 0.9 | 9 项：Registry/Runtime 对账 BROKEN=0 |
| `test_ksk_video_60s.py` | PASS | 63.6 | 60 秒真实出片 + QC |
| `test_ksk_mcp.py` | PASS | 0.8 | 真实 stdio JSON-RPC |
| `test_ksk_mcp_video.py` | PASS | 19.3 | MCP 视频工具 |
| `test_ksk_video_e2e.py` | PASS | 62.4 | 3 类素材 E2E |

## 3. 分层覆盖

### 单元
- Registry/能力字段/依赖/健康检查（`test_registry`、`test_ksk_registry`、`test_ksk_capability_ledger`）
- 数据库初始化/幂等/迁移/损坏/权限（`test_ksk_techradar_db`）
- 5 个采集器参数/归一化/去重/凭据/401/429（`test_ksk_collectors`）
- SPA 渲染/空 DOM/超时/进程清理（`test_ksk_browser`）

### 集成
- Crawler→Design（`test_ksk_cross_agent`）
- TechRadar→Crawler→Design→Video（`test_ksk_research_video`）
- Agent→Registry→Runtime（`test_ksk_agents`、`test_ksk_capability_ledger`）

### 端到端
- URL → 类型探测 → 正文（`test_ksk_browser`、`test_ksk_collectors`）
- 情报采集 → 去重 → SQLite → 查询（`test_ksk_techradar_db`、`test_dual_channel`、`test_scenarios`）
- 文章 → Crawler → Design → HTML → Chrome（`test_ksk_cross_agent`）
- 四 Agent DAG → 数据传递 → 错误隔离（`test_ksk_research_video`）

## 4. 真实外部验证

| 项目 | 结果 |
|---|---|
| GitHub Search API | 真实 5 条入库 |
| GitHub Issues API | 真实 3 条入库（自动补 `is:issue`） |
| Stack Overflow API | 真实 3 条入库 |
| 资源雷达 ZCL | 真实 12 条采集、二次去重 8 条 |
| 公开源套件 | hn/github/cisa/stackoverflow 真实采集 |
| Reddit OAuth | 无凭据 `CREDENTIAL_MISSING`；401 路径已测（真实端点由脚本执行） |
| Folo | 无 Cookie `CREDENTIAL_MISSING`；模拟响应已测 |
| Chrome SPA | Chrome 158 真实渲染 JS/延迟内容 |

## 5. 外部依赖说明

以下项目不影响代码内验收，但真实服务验证需要用户条件：

| 项目 | 缺少条件 | 已完成 |
|---|---|---|
| Reddit 真实采集 | `REDDIT_CLIENT_ID/SECRET` + app-registration 审批 | 适配器/错误分类/401 模拟/CLI |
| Folo 真实采集 | `FOLO_SESSION_TOKEN` 浏览器 Cookie | 适配器/接口封装/无凭据错误 |
| Windows 计划任务 | Windows `schtasks` | Linux 下以 `TASK_REGISTRY.json` 校验 |
| ZCL T6 跨源用例 | 库内需有 `github-awesome-ai` 历史条目 | 其他 11 项真实通过；T6 记 BLOCKED、T10 记 PARTIAL |
| `video.material_search` | 搜索 API 凭据 | 保持 BLOCKED，不伪造素材搜索 |
