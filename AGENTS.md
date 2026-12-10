# AGENTS.md — 00_skiill_ku 2.0 运行时入口（模型/Agent 先读这份）

> 库根：当前仓库（不再假设 `D:\00_skiill_ku`）
> 结构版本：2026-12-09 / 2.0
> 关系：**库是源；`ksk_platform` 是运行时；`skills/` 是标准技能入口；Trae 通过 MCP 调用运行时。**

---

## 0. 三条硬规则

1. **先调用运行时，再读文档**。视频/任务/能力/插件优先用 `scripts/ksk` 或 MCP 工具；不要把几十个 `SKILL.md` 再手工拼一遍。
2. **没有产物不算完成**。视频要有 `final.mp4` + EDL + 技术/Editorial QC；任务要有 `workflow_id` 与状态；采集要有落盘文件。
3. **状态只认实测**。`PASS` 必须能在 `tests/`、`_reports/`、`.ksk/` 或 SQLite 找到证据；缺凭证写 `BLOCKED / NOT_TESTED`，禁止假装读过/跑过。

---

## 1. 统一入口

| 场景 | 入口 |
|---|---|
| Trae / MCP 客户端 | `scripts/ksk-mcp`（stdio JSON-RPC，15 tools） |
| 命令行 | `scripts/ksk ...` 或 `.venv/bin/python -m ksk_platform.cli ...` |
| 健康检查 | `scripts/ksk doctor`、`scripts/ksk capabilities` |
| 任务状态 | `scripts/ksk status --workflow <id>` / `--task <id>` |
| 恢复 | `scripts/ksk resume <id> --retry-failed` |
| 插件 | `scripts/ksk plugins list|check|health|refresh|lock` |

MCP 工具：

`ksk_doctor`、`ksk_capabilities`、`ksk_plan`、`ksk_run`、`ksk_video_produce`、
`ksk_video_analyze`、`ksk_status`、`ksk_resume`、`ksk_pause`、`ksk_cancel`、
`ksk_approve`、`ksk_model_status`、`ksk_plugin_list`、`ksk_plugin_check`、`ksk_plugin_refresh`。

---

## 2. 路由表（2.0 版）

| 请求特征 | 域 | 首选动作 |
|---|---|---|
| 剪辑 / 成片 / 宣传片 / 人物故事 / 混剪 / 分镜 / 竖屏 / 30秒 / 60秒 | `video` | `ksk_video_produce`（MCP）或 `scripts/ksk video produce` |
| 只分析视频/素材 | `video` | `ksk_video_analyze` |
| 抓网站 / 采集正文 / 批量下载 / 反爬 | `crawler` | `ksk_run`（传 `url` 或 `file`）；正文抽取走 `crawler.extract_article` |
| 技术选型 / 趋势 / 开源项目 / 本地情报 | `techradar` | `ksk_run`（`techradar.query`）；**本机缺 `techradar.db` 时 BLOCKED** |
| PPT / 原型 / 信息图 / 设计 | `design` | **BLOCKED**：本克隆没有 `04_design/`；不要伪造 |
| 求职 / 岗位 / 简历 | `jobsearch` | 只有文档/旧运行时；未迁移前 BLOCKED |
| BOSS 自动投递 | `boss` | 仅 Windows/Node 旧链路；不纳入跨平台运行时 |
| 需求分析 / 数据库 / 课程 / 论文 | `school` | 读 `05_school/`（若本地存在）；非运行时能力 |
| 维护平台本身（审计/迁移/插件） | `platform` | `ksk_doctor` + `ksk_capabilities` + `tests/test_ksk_*` |

**易混边界**

- 只打开一篇网页、总结已给文章 → 不触发 crawler。
- 只讨论剪辑理论、不产出成片 → 不触发 video 全流程。
- 只讨论技术概念 → 不触发 techradar。
- 画面“好看”不是选镜理由；必须能说出故事节点、评分与证据。

---

## 3. 视频导演协议（必须遵守）

```text
素材理解 → Story Brief → 可解释选镜 → Storyboard → EDL
→ 低清粗剪 + 联系表 → 连续性/Editorial 门禁
→ 正式渲染 → 技术 QC → Editorial QC → 交付清单
```

- **不允许**从素材列表直接写 EDL/FFmpeg。
- 每个镜头必须有：`story_beat`、`shot_role`、`reason`、`score`、`evidence`。
- 每个故事节点必须回答：表达什么、观众为什么看、如何连接前后、需要什么画面/声音。
- 不允许重复镜头凑时长；素材不足必须报 shortfall，不得静默复用。
- 无视觉模型时，画面语义/景别/情绪 = `UNKNOWN`；无词级 ASR 时，对白切点 = `UNKNOWN`。
- 粗剪门禁不合格 → 自动重排 EDL（最多 2 次），不得用转场/滤镜掩盖。
- 技术 QC + Editorial QC 都通过才可交付；自动评分不替代人工看片。
- 不自动公开发布；发布只做 dry-run / 人工批准。

---

## 4. 任务状态与产物

- 数据库：`.ksk/ksk.db`（SQLite，WAL）。
- 工作区：`.ksk/workspaces/<workflow_id>/`。
- 缓存：`.ksk/cache/`（素材档案、帧、模型缓存）。
- 状态：`PENDING / READY / RUNNING / WAITING_APPROVAL / PAUSED / RETRYING / SUCCEEDED / FAILED / CANCELLED / BLOCKED / SKIPPED`。
- 失败任务可 `resume --retry-failed`；BLOCKED 任务只在上游成功后自动解除，不会抢跑。
- 任务 ID 全局为 `<workflow_id>__<local_task_id>`；`status` 里同时给 `local_task_id`。

---

## 5. 环境

| 项 | 值 / 规则 |
|---|---|
| Python | 3.10+；本项目 `.venv`（Ubuntu 实测 3.12.3） |
| 依赖 | `requirements.txt` 固定版本；可选依赖默认不装 |
| ffmpeg | 优先 `KSK_FFMPEG` / `.ksk/bin/ffmpeg` / PATH / imageio-ffmpeg 完整构建 |
| ffprobe | 优先 `KSK_FFPROBE` / `.ksk/bin/ffprobe` / PATH / Trae 自带（仅探测） |
| 注意 | Trae 自带 ffmpeg 是裁剪版（无 mjpeg/volume/setpts/drawtext），不能当主渲染 |
| Windows | PATH 或环境变量；`tool_env()` 无符号链接权限时生成 `.cmd` shim；不硬编码盘符 |

---

## 6. 能力注册与插件

- 注册表：`CAPABILITY_REGISTRY.yaml`（v2，运行时读取）。
- 运行时能力必须有：`entrypoint`、`input_schema`、`output_schema`、`dependencies`、`required_plugins`、`required_models`、`permissions`、`timeout`、`retry_policy`、`fallback`、`health_check`、`acceptance_tests`、`status`。
- `PASS` 必须有 `verification.test` + 证据；旧 Windows PASS 已降级 `NOT_TESTED`。
- 第三方安装：默认 dry-run；`--approve`；有权限声明的加 `--allow-permissions`；系统工具不自动 sudo。
- 远程 API/MCP 只生成配置候选，不写密钥。
- DSH 插件是 Cordis/DSH 宿主插件，不直接移植；优先上游通用项目 + 标准 MCP。

---

## 7. 验收

| 套件 | 命令 | 断言 |
|---|---|---|
| 注册表 | `.venv/bin/python tests/test_ksk_registry.py` | 46 项、运行时 entrypoint、健康检查 |
| 意图 | `tests/test_ksk_intent.py` | 用户例句→9 步视频 DAG；缺库/未迁移域拒绝；generic 不误触发 |
| 状态 | `tests/test_ksk_state.py` | 持久化/重启/审批/暂停/取消 |
| DAG | `tests/test_ksk_dag.py` | 并发/依赖/重试/超时/恢复/取消 |
| 路由 | `tests/test_ksk_router.py` | 真实 HTTP 假 provider/费用/缓存/视觉守卫/预算 |
| 插件 | `tests/test_ksk_plugin_manager.py` | 权限/ dry-run/配置候选/锁定 |
| 导演 | `tests/test_ksk_video_director.py` | Story/选镜/EDL/连续性/Editorial/ASR/重复 |
| MCP | `tests/test_ksk_mcp.py`、`tests/test_ksk_mcp_video.py` | 真实 stdio + 视频工具 |
| 视频 E2E | `tests/test_ksk_video_e2e.py` | 3 类素材，技术 PASS，Editorial ≥80 |
| 前后对比 | `tests/compare_before_after.py` | 真实基线 vs 导演链路 |
| 全量 | `tests/run_all.py` | **PASS 15 / PENDING 1 / BLOCKED 7 / FAIL 0**（2026-12-10，报告 `_reports/TEST_REPORT_20261210_235244.md`） |

BLOCKED 是退出码 3：缺 `06_techradar/data/techradar.db` 或客户端壳/规则未安装；
未执行断言，不算 PASS，也不算代码 FAIL。恢复本地数据/安装客户端后重跑即可。

---

## 8. 红线

- 不编造 URL、Star、发布时间、运行结果、视频产物。
- 不把未测试写成 PASS；不把技术 QC 当剪辑质量。
- 不把文本模型伪装成视觉模型；不根据单帧猜镜头运动。
- 不在文件/日志/回答里打印 Token / Cookie / API Key。
- 不自动公开发布视频或文章；发布只 dry-run。
- 不为了“架构好看”引入 DSH/Cordis 等不必要运行时。
