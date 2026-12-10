# VERIFICATION_RULES.md — 00_skiill_ku 2.0 验收语义

## 1. 能力状态

`DISCOVERED` → `CONFIGURED` → `CONNECTED` → `PASS`；旁路：`PARTIAL / BLOCKED / FAIL / NOT_TESTED / DEPRECATED`。

- 旧 Windows 时代 `PASS` 若在本机不能复现，必须降级为 `NOT_TESTED` 并注明来源。
- `PASS` 必须在该能力的 `verification.test` 指向的测试或 `_reports/`/`.ksk/` 找到证据。

## 2. 任务状态

`PENDING / READY / RUNNING / WAITING_APPROVAL / PAUSED / RETRYING / SUCCEEDED / FAILED / CANCELLED / BLOCKED / SKIPPED`。

- `SUCCEEDED` 只表示该任务执行成功，不等于业务可交付。
- 视频交付必须 `video_technical_qc.verdict=PASS` 且 `video_editorial_qc.delivery_approved=true`。
- `FAILED` 不得被包装成 `WARN`；`BLOCKED` 不得被包装成 `PASS`。

## 3. PASS 五条件（全部满足）

1. 命令/工具真实执行并记录退出码；
2. 输出文件或数据真实存在（路径 + 大小/哈希）；
3. 核心字段或媒体可被解析；
4. 结果符合明确预期；
5. 日志/证据可复查（`_logs/`、`_reports/`、`.ksk/`、SQLite）。

只有语法检查、只有工具列表、只有配置文件 → 最多 `CONFIGURED`，禁止 `PASS`。

## 4. 测试矩阵

| 套件 | 脚本 | 关键断言 | 证据 |
|---|---|---|---|
| 注册表 | `tests/test_ksk_registry.py` | 46 项解析、17 项 runtime entrypoint、健康检查、planner 读取 | stdout |
| 意图规划 | `tests/test_ksk_intent.py` | 用户例句→9 步视频 DAG；缺库/未迁移域显式拒绝；generic 不误触发 | stdout |
| 状态 | `tests/test_ksk_state.py` | 持久化/重开/claim/恢复/审批/暂停/取消 | SQLite |
| DAG | `tests/test_ksk_dag.py` | 并发/依赖/环检测/重试/超时/阻断/审批/暂停/恢复/取消/崩溃 | stdout + DB |
| 模型路由 | `tests/test_ksk_router.py` | 真实本地 OpenAI 兼容 HTTP、usage/cost/cache/视觉守卫/本地降级/预算/不泄露密钥 | stdout |
| 插件 | `tests/test_ksk_plugin_manager.py` | 目录/健康/权限门/ dry-run/配置候选/系统拒绝/锁定/冲突 | stdout + lock |
| 导演 | `tests/test_ksk_video_director.py` | Story Brief/选镜评分/EDL/连续性/ASR 切词/重复/不足素材 | stdout |
| MCP | `tests/test_ksk_mcp.py` | initialize/tools list/tools call/ping/error | stdio JSON |
| MCP 视频 | `tests/test_ksk_mcp_video.py` | `ksk_video_produce` 真实执行到 SUCCEEDED，技术/Editorial 输出可查 | MCP 返回 + DB |
| 视频 E2E | `tests/test_ksk_video_e2e.py` | 3 类素材（promo/interview/narrative）技术 PASS、Editorial ≥80、可交付 | 5 类产物 + QC |
| 前后对比 | `tests/compare_before_after.py` | 基线 vs 导演链路 Editorial/节点覆盖 | 视频 + JSON/MD |
| 旧视频回归 | `tests/test_video_pipeline.py` | 合成视频/参考分析/技术 QC/dry-run | 退出码 + QC |
| 旧注册表 | `tests/test_registry.py` | 字段/状态/适配文档 | stdout |

## 5. 视频验收（3 类素材）

每类必须留下：

1. 原始素材清单（含 `license_status`）；
2. 镜头分析结果（`materials.json`，UNKNOWN 保留）；
3. Story Brief（`story_brief.json|md`）；
4. Storyboard（`storyboard.json|md`）；
5. EDL（`edl_approved.json`）；
6. 粗剪（`rough_v1.mp4`）与联系表（`contact_sheet.jpg`）；
7. 最终视频（`final.mp4`）；
8. 技术 QC（`video_qc.json|md`）；
9. Editorial QC（`editorial_qc.json|md`）；
10. Token/费用统计（`model_calls`，本地规则为 0）；
11. 失败与修复记录（工作流事件/审计报告）。

只有“能跑通 FFmpeg”不算视频能力验收；必须证明故事节点覆盖、选镜理由、EDL/渲染一致、双层 QC。

## 6. Editorial QC 规则

100 分制：叙事逻辑 25、镜头相关性 20、连续性 20、节奏 15、声音设计 10、技术质量 10。
建议通过线 80；硬门禁优先：

- 严重叙事断裂（节点缺失/顺序错误）；
- 有词级证据的对白切断；
- 重复镜头/重复取材；
- 素材授权未确认；
- 技术 QC FAIL；
- 渲染与 EDL 不一致。

自动评分不是人类审美判断；`human_review_required` 必须保持 true。

## 7. 测试数据

- 视频 fixture 一律用 `tests/make_video_fixtures.py` 本地合成，不下载版权素材。
- sidecar `license_status=owned` 仅用于合成测试；真实素材必须给出真实授权状态。
- 网络用例只打公开、免登录、低频接口；失败按 BLOCKED 记录，不循环重试。
- 发布测试只允许 dry-run；断言产物中不含真实发布调用。
- 不把文本模型用于图片；不把单帧当成镜头运动证据。

## 8. 证据归档

- 测试日志：`_logs/`（本地生成，git 忽略）。
- 视频工作流：`.ksk/workspaces/<workflow_id>/`。
- 任务/模型统计：`.ksk/ksk.db`。
- 报告：`AUDIT_REPORTS/`（审计、插件核查、前后对比、最终报告）。
- 验收汇总：`AUDIT_REPORTS/ACCEPTANCE_20261210.json`（3 类 30s 成片 + 产物路径 + QC 分数）。
- 独立探测：`AUDIT_REPORTS/ACCEPTANCE_VERIFY_20261210.json`（PyAV 复核时长/分辨率/编码/哈希）。
- 任何 `PASS` 报告必须能指回上述路径之一。

## 9. 2026-12-10 全量实测

`tests/run_all.py`：**PASS 15 / PENDING 1 / BLOCKED 7 / FAIL 0**（报告 `_reports/TEST_REPORT_20261210_235244.md`）。

- BLOCKED 原因：7 套旧测试依赖 `06_techradar/data/techradar.db` 或已安装的客户端壳/规则；
  这些是用户本地数据/安装态，不是仓库代码失败。缺失时测试返回退出码 3，运行器单列为 BLOCKED。
- PENDING：`test_remediation` 的 `render.py` 字幕渲染需要 drawtext 与中文字体，本机不满足；
  其余断言（FTS/时间/标签/来源/关联/状态机/四周期/BGM 闸门）全部通过。
- 不把 BLOCKED/PENDING 写成 PASS，也不把未配置的 DeepSeek/视觉模型写成已调用。
