# 00_skiill_ku 插件平台审计（升级前基线）

- 审计日期：2026-12-09
- 审计对象：`/home/user/Dev/Projects/pyproject/00_skill_ku`（develop 分支，git 工作区初始干净）
- 运行环境：Ubuntu 24.04、Python 3.12.3、Node v26.14.0；系统 PATH 无 ffmpeg/ffprobe；Trae CN 自带 ffmpeg 6.1.1（裁剪版，无 mjpeg/volume/setpts）
- 审计方法：读代码 + 跑命令 + 查产物；不以 README / YAML 状态声明代替运行证据

---

## 1. 结论摘要

升级前，这个仓库是一个**高质量的个人 Skill 文档与脚本库**，不是插件平台，也不是可被 Trae 自动调度的运行时。

| 能力问题 | 升级前事实 | 代码证据 |
|---|---|---|
| 能力注册表是否被程序读取 | **没有运行时读取**。只有 `tests/test_registry.py` 做字段/枚举校验 | [tests/test_registry.py](../tests/test_registry.py#L20-L33) |
| 是否有统一任务入口 | 没有。每个域靠 SKILL.md 路由，用户/模型手动选脚本 | [AGENTS.md](../AGENTS.md#L17-L28) |
| 是否有统一调度器 | 没有。不存在 orchestrator / DAG / scheduler 运行时代码 | 全库 grep `orchestrator|workflow_id|task_store` 仅命中文档 |
| 是否能按任务自动匹配多个技能 | 不能。只有关键词路由表，没有能力规划 | [AGENTS.md](../AGENTS.md#L21-L26) |
| 是否能形成有依赖的执行流程 | 不能。视频链路是一条脚本调用建议，不是可恢复 DAG | [02_video/SKILL.md](../02_video/SKILL.md#L21-L36) |
| 是否能监控任务状态 | 没有任务状态库。只有部分脚本自己写 JSON 报告 | `02_video/scripts/*.json` 产物，无 task_id/状态机 |
| 中途失败能否恢复 | 不能。脚本失败即退出，需人工从头重跑 | `montage_edit.py` 直接 `raise`/`return 2` |
| 是否有插件安装/卸载/版本/健康检查 | 没有。依赖散落在两个 requirements，版本冲突 | [requirements.txt](../requirements.txt) 中 `imageio-ffmpeg` 出现 7.1 与 0.8.1 两次 |
| 是否有统一模型路由/成本控制 | 没有。模型调用散落在提示词与外部客户端 | 全库无 router/token/cost 运行时代码 |
| Trae 是否能调用全部能力 | 不能。只有 3 个 SKILL 安装壳，没有 MCP Server | [adapters/trae/README.md](../adapters/trae/README.md#L3-L11) |

---

## 2. 逐项能力审计

### 2.1 能力注册表

- **当前是否存在**：YAML 存在，27 项能力，字段完整。
- **代码实际位置**：`CAPABILITY_REGISTRY.yaml`。
- **是否真实执行**：升级前否。唯一读取点是 `tests/test_registry.py`，它只检查 `REQUIRED_FIELDS` 与状态枚举，不执行 `verify_steps`。
- **是否被其他模块调用**：否。全库无 `import` / 运行时 loader。
- **是否有测试**：只有结构测试，无行为测试。
- **缺陷**：
  - `status: PASS` 来自 Windows 主机历史实测，当前 Linux 主机不能复现；
  - `preferred_impl` 是文档路径，不是可执行入口；
  - 缺 `input_schema` / `output_schema` / `entrypoint` / `timeout` / `retry_policy` / `health_check`；
  - 没有依赖解析，`depends_on` 仅供人读。
- **决策**：保留全部历史条目，升级为 schema v2；新增 `entrypoint`、健康检查、验收测试与运行时字段；旧条目 `runtime.enabled=false`，不再冒充可执行能力。

### 2.2 统一入口 / MCP

- **升级前**：没有 MCP Server、没有 CLI 总入口。Trae 只能通过 `~/.trae-cn/skills` 的 3 个壳读 SKILL.md，再让模型手动读脚本。
- **证据**：`adapters/trae/README.md` 只描述技能发现与 MCP 配置候选，没有仓库内 MCP 实现。
- **缺陷**：无法被 Trae 以工具形式调用；无法列出工具、参数校验、超时、状态查询。
- **决策**：新增 `ksk_platform/mcp_server.py`（stdio JSON-RPC）与 `scripts/ksk` CLI；以标准 MCP 作为插件核心，不伪造 Trae 私有格式。

### 2.3 调度与状态

- **升级前**：不存在。视频脚本 `montage_edit.py` 读取 EDL 后直接逐段渲染，失败即抛异常。
- **证据**：[montage_edit.py](../02_video/scripts/montage_edit.py#L251-L295)；无 `task_id`、无 SQLite、无重试/恢复。
- **缺陷**：无法暂停、恢复、取消、断点续跑；无法知道 8 个段中哪一段失败；无法避免重复渲染。
- **决策**：新增 SQLite 任务库与 DAG 调度器；视频 9 个能力注册为 DAG 任务，状态持久化。

### 2.4 视频剪辑链路

现有视频能力是“可执行的素材工具集”，不是“导演系统”。

| 模块 | 事实 | 缺陷 |
|---|---|---|
| `shot_detect.py` | PySceneDetect 真镜头切点 | 只给边界，不决定叙事 |
| `shot_analyze.py` | 人脸占比判景别、帧差判运动 | 无脸即无法判景别；把“占比”当“景别”有系统性偏差 |
| `person_scan.py` | YuNet + SFace 人物检索 | 需模型权重，本机未下载；远景/侧脸漏检 |
| `validate_narrative.py` | 校验 `emotion` / `role` 等**已标注字段** | 不是理解叙事；缺字段时只 warn |
| `montage_edit.py` | EDL → 逐段裁剪 → 拼接 → QC | 输入 EDL 已由人/模型凭感觉写好；没有 Story Brief、选镜评分、粗剪门禁 |
| `video_qc.py` | 黑屏/静音/冻结/时长/画幅 | 纯技术 QC，不能判断故事是否成立 |
| `edl_io.py` | CMX3600 最小读写 | 只做格式互操作，不做创作决策 |

- **关键证据**：
  - `shot_analyze.classify_scale()` 仅按人脸面积阈值分类（[shot_analyze.py](../02_video/scripts/shot_analyze.py#L40-L47)）。
  - `validate_narrative.validate()` 依赖时间轴里的 `emotion` 字段（[validate_narrative.py](../02_video/scripts/validate_narrative.py#L194-L214)）。
  - `montage_edit.main()` 直接读取 `edl["segments"]` 渲染（[montage_edit.py](../02_video/scripts/montage_edit.py#L251-L295)）。
  - `video_qc.judge()` 只检查技术项（[video_qc.py](../02_video/scripts/video_qc.py#L107-L163)）。
- **结论**：升级前不存在“素材理解 → 故事 → 选镜 → 分镜 → EDL → 粗剪 → 精剪 → 双重 QC”的决策链。它可以从一个已经写好的 EDL 渲染，但不能解释为什么选这些镜头。
- **决策**：保留并复用 `shot_detect`、`montage_edit` 的时长守卫、`video_qc`、`edl_io`；新增导演层与 Editorial QC，不重复实现 FFmpeg 拼接。

### 2.5 业务域完整性

- README 宣称 `03_design/` 与 `05_school/` 存在（[README.md](../README.md#L18-L19)），但当前克隆中**两个目录都不存在**。
- `CAPABILITY_REGISTRY` 中 C21（花叔 Design）标记 PASS，但本机没有 `03_design/`；这是历史状态，不可复现。
- `04_techradar/data/techradar.db` 未随 git 跟踪（`.gitignore` 忽略 `*.db`），所以 `radar_query` 在当前克隆不可运行。
- **决策**：不伪造。`design.produce`、`techradar.query`、`video.material_search` 标记 BLOCKED；旧 PASS 降级为 NOT_TESTED 并注明 Windows 历史来源。

### 2.6 环境与依赖

- `requirements.txt` 中 `imageio-ffmpeg==7.1` 与 `imageio-ffmpeg==0.8.1` 重复；多个版本号（OpenCV 5.0、Python 3.14、ffmpeg 9.0.2）与本机不符。
- 系统无 ffmpeg/ffprobe；Trae 自带 ffmpeg 6.1.1 是裁剪版：
  - `ffmpeg -filters` 无 `volume`、`volumedetect`、`loudnorm`、`setpts`、`drawtext`；
  - 不能直接跑 `video_qc.py`/`montage_edit.py`。
- **决策**：运行时优先使用 `imageio-ffmpeg` 的完整 7.0.2 静态构建；ffprobe 使用 Trae 自带 6.1.1（仅探测）；`tool_env()` 为子进程建立 `<runtime>/bin/ffmpeg|ffprobe` 链接并注入 PATH；Windows 保留 PATH/环境变量回退。

---

## 3. 保留 / 重构 / 替换

| 对象 | 决策 | 原因 |
|---|---|---|
| `shot_detect.py` | 保留 | 确定性切点，已验证；导演层直接复用 |
| `video_qc.py` | 保留 | 技术 QC 完整；作为 Editorial QC 的技术分输入 |
| `montage_edit.py` | 保留 + 小修 | 时长守卫、混音、A/V 同源都是资产；仅修复相对路径 concat 解析 |
| `edl_io.py` | 保留 | CMX3600 互操作，不参与创作决策 |
| `shot_analyze.py` | 保留但降级为事实采集 | 景别仅在有人脸时给低置信度结果，无脸标 UNKNOWN |
| `validate_narrative.py` | 保留为兼容校验 | 依赖标注，不能替代导演层 |
| `person_scan.py` | 保留为可选 | 缺权重时不可用，不阻塞主链路 |
| `CAPABILITY_REGISTRY.yaml` | 重构 | v2 schema，运行时读取；旧条目保留兼容 |
| `requirements.txt` | 替换 | 固定本机实测版本，移除重复/不可复现声明 |
| README / AGENTS / INSTALLATION_GUIDE | 重写相关章节 | 原文档是 Windows 路径与手工流程，与运行时不一致 |

---

## 4. 升级前量化基线

- 能力注册表：46 项（升级后；升级前 27 项），其中运行时能力 17 项。
- 升级前可被程序调用的能力：0 项（无 MCP / 无 runtime loader）。
- 升级前统一任务状态：0 张表。
- 升级前视频 E2E 证据：`tests/test_video_pipeline.py` 只验证“合成视频 → 参考分析 → 技术 QC → dry-run”，不验证叙事/选镜/EDL 一致性。
- 升级前对比基线（升级后实测）：同一 30s 素材，文件名顺序等长拼接 Editorial 46.0 分、技术 PASS、0/7 故事节点；导演链路 93.0 分、技术 PASS、7/7 节点。详见 [VIDEO_BEFORE_AFTER.md](./VIDEO_BEFORE_AFTER.md)。

---

## 5. 审计后新增的运行时事实

- `ksk_platform/registry.py`：运行时读取 YAML、校验 entrypoint、执行健康检查。
- `ksk_platform/state.py`：SQLite workflow/task/event/model_call/plugin_state。
- `ksk_platform/dag.py`：并发、依赖、重试、超时、暂停、恢复、取消、审批、断点恢复。
- `ksk_platform/router.py`：模型路由、真实 `/models` 探测、Token/费用、缓存、预算、视觉模型守卫。
- `ksk_platform/mcp_server.py`：真实 MCP stdio，15 个工具。
- `ksk_platform/video/*`：Story Brief、选镜评分、连续性、Storyboard/EDL、粗剪、Editorial QC。
- `ksk_platform/plugin_manager.py`：插件目录、健康、权限、冲突、dry-run、回滚、锁。

这些能力不是本文档声明：对应测试与真实产物见 [PLUGIN_PLATFORM_2.0_FINAL_REPORT.md](./PLUGIN_PLATFORM_2.0_FINAL_REPORT.md)。
