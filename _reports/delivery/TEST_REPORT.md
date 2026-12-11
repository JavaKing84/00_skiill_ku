# 测试报告（2026-12-11，2.2）

## 1. 全量结果

```
SUMMARY: PASS=22 PENDING=1 BLOCKED=7 FAIL=0
REPORT:  _reports/TEST_REPORT_20261211_*.md
```

- PASS：真实执行通过
- PENDING：功能通过但存在外部前置（如真实库未就绪但已用临时 schema 验证）
- BLOCKED：缺 `04_techradar/data/techradar.db` 或客户端壳/规则未安装；不是失败
- FAIL：0

## 2. 本次新增/强化的套件

| 套件 | 断言数 | 覆盖 |
|---|---|---|
| `test_ksk_licensing.py` | 45 | 六状态、用途门禁、不推断、降级、覆盖开关剥离、台账、音乐、发布、重剪 |
| `test_ksk_license_degrade.py` | 30 | A–E + 素材替换 + 断点恢复，真实调度 + 真实渲染 |
| `test_ksk_video_60s.py` | 19 | 60 秒成片、技术 QC、Editorial、发布检查、EDL/Storyboard 一致 |
| `test_ksk_college_models.py` | 14 | 主备切换、超时、401、JSON、探测分阶段、缺 Key、本地兜底、显式失败 |
| `test_ksk_plugin_sdk.py` | 16 | 插件发现/校验/依赖/禁用/防遮蔽/真实 DAG 执行 |
| `test_ksk_webui.py` | 7 | 只读看板 JSON/HTML、无凭据泄漏 |
| `test_ksk_partial.py` | 4 | 可选失败 → SKIPPED + PARTIAL_SUCCESS；必选失败 → FAILED |

回归：`test_ksk_registry`（50 项/21 runtime）、`test_ksk_intent`（11 步）、
`test_ksk_mcp`（15 tools）、`test_ksk_mcp_video`（真实 tools/call）、
`test_ksk_video_e2e`（3/3 技术 PASS + Editorial ≥80）、`test_ksk_video_director`（92.9）。

## 3. 关键证据

- 60 秒：`_reports/archive/VIDEO_60S_RUN.json`
- 模型：`_reports/delivery/evidence/COLLEGE_MODELS_PROBE.json`
- 全量日志：`_reports/TEST_REPORT_20261211_013513.md`
- 安全：`_shared/secret_scan.py` 对暂存文件 0 命中

## 4. 未覆盖/未验证

- 学院模型认证后的文本/多轮/流式/工具/长上下文/并发：**BLOCKED（无密钥）**
- 视觉/多模态：**未验证**
- 真实影片/音乐素材：**未使用**（没有授权素材；测试全部为合成自有）
- 插件沙箱与权限强制：**未实现**
- 真实平台发布：**未实现**（只有门禁）

## 5. 复现

```bash
cd /home/user/Dev/Projects/pyproject/00_skill_ku
.venv/bin/python tests/run_all.py
.venv/bin/python tests/test_ksk_video_60s.py
.venv/bin/python tests/test_ksk_license_degrade.py
.venv/bin/python tests/test_ksk_college_models.py
.venv/bin/python tests/test_ksk_plugin_sdk.py
.venv/bin/python scripts/probe_college_models.py
```
