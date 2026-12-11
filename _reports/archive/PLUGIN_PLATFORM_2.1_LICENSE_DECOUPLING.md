# 2.1 授权状态与导演流水线解耦报告

- 日期：2026-12-11
- 基线：`develop` @ `85272e0`（2.0）
- 范围：`ksk_platform/` 运行时、`CAPABILITY_REGISTRY.yaml`、`tests/`
- 结论：**已完成**（授权检查与剪辑解耦、降级路径、发布门禁、60 秒端到端全部落地并通过测试）

---

## 1. 审计：改造前的真实阻塞点

以下是读代码确认的问题，不是推测。

| # | 位置 | 原行为 | 后果 |
|---|---|---|---|
| 1 | `ksk_platform/video/editorial_qc.py`（旧 rights gate） | 任何素材 `license_status` 不在 `{owned, cleared, cc0, public_domain, licensed}` 就写入 `hard_reasons` | 一个授权不明的素材让整条成片 `delivery_approved=False`，且粗剪门禁连带失败 |
| 2 | `ksk_platform/video/pipeline.py::material_ingest` | `if not result["ok"]: raise RuntimeError` | 单个文件解码失败 → 整个工作流失败，其他素材全部浪费 |
| 3 | `ksk_platform/video/materials.py::analyze_materials` | `"ok": not errors and bool(results)` | 把“部分失败”等同于“整体失败” |
| 4 | `ksk_platform/video/pipeline.py::storyboard_cap` | 无镜头直接 `raise`；EDL 校验不过直接 `raise` | 素材全部受限时，Story Brief 之后全部中断，EDL 不落盘 |
| 5 | `ksk_platform/planner.py::_video_plan` | DAG 只有 9 个任务，无音乐分析、无发布检查、无审片重剪 | 没有“节拍卡点”和“发布前授权”这两个真实环节 |
| 6 | `ksk_platform/state.py` / 调度器 | 只有 FAILED，没有“素材缺口”这一非代码失败语义 | 素材问题被伪装成代码失败，无法恢复 |
| 7 | `ksk_platform/orchestrator.py` | 无素材替换入口；`$input` 只从 workflow context 解析 | 想换素材只能建新工作流，已有工程作废 |

同时确认：注册表被 planner 真实消费（`_require` 拒绝 BLOCKED/FAIL），MCP 走同一 orchestrator，不存在第二套架构。

---

## 2. 新架构：授权状态与创作流水线解耦

### 2.1 模块边界

```
Planner        ksk_platform/planner.py           意图 → 12 个能力组成的 DAG
Director       ksk_platform/video/story.py       Story Brief：主题/结构/情绪曲线/节点时长
Crawler        01_crawler（既有）                只产出素材文件；授权字段由采集清单记录
Asset Analyzer ksk_platform/video/materials.py   镜头/音频/画面事实 + 授权记录
Music Analyzer ksk_platform/video/music.py       BPM/节拍/能量分段（numpy 自算）
Storyboard     ksk_platform/video/storyboard.py  Storyboard + EDL（含节拍吸附）
Editor         ksk_platform/video/{selector,render,revision}.py  选镜/粗剪/精剪/按反馈重剪
QC             ksk_platform/video/{editorial_qc,render}.py       Editorial 100 分 + 技术 QC
Publisher      ksk_platform/video/publish.py     发布前逐素材授权与平台规则
Rights         ksk_platform/licensing.py         独立台账：状态、用途判定、持久化
```

`licensing.py` 不 import 任何视频模块；`editorial_qc.py` 对授权只做展示，不做判定；发布判定只由 `publish.py` 做一次。这就是解耦点。

### 2.2 调度流程（默认 11 步，含审片反馈时 12 步）

```
                    ┌──────────────┐
                    │ video_ingest │ 素材理解 + 授权台账
                    └──────┬───────┘
             ┌─────────────┼──────────────┐
             ▼             ▼              ▼
      ┌────────────┐ ┌────────────┐ ┌──────────────┐
      │ video_story│ │ video_music│ │ (受限素材：   │
      │ Story Brief│ │ BPM/节拍   │ │  只阻断该素材)│
      └─────┬──────┘ └─────┬──────┘ └──────────────┘
            ▼              │
      ┌────────────┐       │
      │video_select│       │
      └─────┬──────┘       │
            ▼              ▼
      ┌─────────────────────────┐
      │ video_storyboard        │ Storyboard + EDL（节拍吸附）
      └────────────┬────────────┘
                   ▼
      ┌─────────────────────────┐
      │ video_rough             │ 低清粗剪 + 叙事门禁（最多重排 2 次）
      └────────────┬────────────┘
                   ▼
      ┌─────────────────────────┐   review 存在时插入
      │ video_revise（可选）     │   替换/删除/伸缩，失败保留原 EDL
      └────────────┬────────────┘
                   ▼
      ┌─────────────────────────┐
      │ video_final             │ 素材缺口 → BLOCKED（非 FAILED）
      └────────────┬────────────┘
                   ▼
      ┌─────────────────────────┐
      │ video_technical_qc      │
      └────────────┬────────────┘
                   ▼
      ┌─────────────────────────┐
      │ video_editorial_qc      │ 叙事25/相关20/连续20/节奏15/声音10/技术10
      └────────────┬────────────┘
                   ▼
      ┌─────────────────────────┐
      │ video_package           │ 交付清单 + 授权摘要
      └────────────┬────────────┘
                   ▼
      ┌─────────────────────────┐
      │ video_publish           │ 发布前授权 + 平台规则
      └─────────────────────────┘
```

### 2.3 新增能力（注册表 46 → 49 项，runtime 17 → 20）

| 能力 | 入口 | 说明 |
|---|---|---|
| `video.music_analyze` | `music_analyze_cap` | ffmpeg PCM → numpy RMS onset → 自相关估 BPM；输出 `beat_grid` 与四段能量；授权不足时 `edl_bgm={}` |
| `video.review_revise` | `review_revise_cap` | 执行结构化审片反馈（remove/replace/trim/extend/global pacing），重建 EDL；校验失败回退原方案 |
| `video.publish_check` | `publisher_cap` | 逐素材判定 publish/commercial_publish，输出 `publish_allowed` + 报告 |

---

## 3. 授权状态管理

### 3.1 六种状态

`AUTHORIZED / USER_OWNED / CC0 / LICENSE_REQUIRED / UNKNOWN / RESTRICTED`

### 3.2 每个素材记录（`AssetRecord`）

`source_url`、`name`、`author`、`license_type`、`proof_url`、`downloaded_at`、`allowed_uses`、`commercial_use`、`modify_allowed`、`redistribute_allowed`、`status`、`basis`、`warnings`、`asset_id`、`replaced_from`。

### 3.3 用途 × 状态矩阵

| 状态 | analyze | draft（内部剪辑） | publish | commercial_publish |
|---|---|---|---|---|
| AUTHORIZED | ✅ | ✅ | ✅（需 license/proof 链接） | ⚠️ 仅当声明可商用 |
| USER_OWNED | ✅ | ✅ | ✅ | ✅ |
| CC0 | ✅ | ✅ | ✅ | ✅ |
| LICENSE_REQUIRED | ✅ | ✅ | ❌ | ❌ |
| UNKNOWN | ✅ | ✅ | ❌ | ❌ |
| RESTRICTED | ✅ | ❌ | ❌ | ❌ |

任何状态下 `redistribute_allowed=False` 或 `modify_allowed=False` 都会阻止 publish；`commercial_use=False` 会阻止 commercial_publish 并给出披露要求。

### 3.4 防绕过规则（已实现，且有测试）

1. **不推断**：`provider`/`site`/`is_free`/“免费下载”不产生授权，只会留下 warning；`status` 保持 UNKNOWN。
2. **不伪造**：`license_status=authorized` 但没有命名许可证或 license/proof 链接 → 自动降级为 `LICENSE_REQUIRED` 并记录 warning。
3. **不可关闭**：`license_override`、`skip_license_check`、`allow_unlicensed` 等 12 个键在 `material_ingest`/`music_analyze`/`publish_check` 入口被剥离，回传 `ignored_policy_inputs`，不参与任何判定。
4. **不静默**：被排除的素材、被扣下的音乐、未登记在台账的 EDL 素材，都出现在 `excluded_assets` / `withheld_reason` / `warnings` 中。

### 3.5 持久化

- 每个工作流：`workspaces/<wf>/01_materials/asset_ledger.json`
- 发布报告：`workspaces/<wf>/11_publish/publish_check.json` + `PUBLISH_CHECK.md`
- 音乐：`workspaces/<wf>/10_music/music_analysis.json`
- 缺口报告：`workspaces/<wf>/05_rough/asset_gap_report.json`

---

## 4. 行为变化：从“一错全停”到“素材级阻断”

| 场景 | 旧行为 | 新行为 | 证据 |
|---|---|---|---|
| A 部分素材不可用 | 分析失败 → 整体 FAILED | 坏文件记入 `analysis_errors`，其余素材继续，成片照常 | `test_ksk_license_degrade.py` A |
| B 音乐授权不明 | 无音乐环节 | 保留 BPM/节拍/能量；`edl_bgm={}`；成片静音；不阻断成片，报告单列 | B |
| C 全部素材不可用 | Storyboard raise，EDL 丢失 | `plan_only` EDL 落盘；`video_final` BLOCKED（`GAP:`），Brief/Storyboard/EDL 保留 | C |
| D 已授权目录 | 无 | 正常剪辑，`publish_allowed=true` | D |
| E 成片准备发布 | 授权混在 Editorial 里 | 独立 `video_publish`；阻断发布但保留成片/EDL/QC | E |
| F 素材替换 | 不支持 | `orchestrator.replace_assets()` 更新 workflow context → 全部下游重算 | F |
| G 断点恢复 | 支持 | 回归通过 | G |

调度语义新增：`CapabilityBlocked` → 任务 `BLOCKED` + `GAP:` 前缀，避免被上游重试循环误唤醒；`refresh_workflow_status` 已有 BLOCKED 语义直接复用。

---

## 5. 文件清单

新增：

- `ksk_platform/licensing.py`（授权状态、记录、用途判定、台账、防绕过）
- `ksk_platform/video/music.py`（音乐分析）
- `ksk_platform/video/publish.py`（发布前检查）
- `ksk_platform/video/revision.py`（审片反馈重剪）
- `tests/test_ksk_licensing.py`（45 项断言）
- `tests/test_ksk_license_degrade.py`（30 项断言，A–G）
- `tests/test_ksk_video_60s.py`（19 项断言，60 秒真实出片）

修改：

- `ksk_platform/video/pipeline.py`：素材导入不再整体失败；新增音乐/发布/重剪能力；缺口路径
- `ksk_platform/video/materials.py`：镜头与授权记录合并；`ok` 语义改为“有可用结果”
- `ksk_platform/video/storyboard.py`：`plan_only` EDL、节拍吸附、EDL 校验输出扩展
- `ksk_platform/video/editorial_qc.py`：移除授权硬门禁，改为信息块
- `ksk_platform/planner.py`：11/12 步 DAG；music/storyboard/publish/revise 接线
- `ksk_platform/executor.py`：`CapabilityBlocked` + `GAP_BLOCK_PREFIX`
- `ksk_platform/dag.py`：GAP 阻断不重试，下游 BLOCKED
- `ksk_platform/state.py`：`update_workflow_inputs`、`reset_workflow_tasks`、允许更新 `input`
- `ksk_platform/orchestrator.py`：`replace_assets`、`license_report`
- `CAPABILITY_REGISTRY.yaml`：新增 3 个 runtime 能力
- `tests/run_all.py`、`test_ksk_intent.py`、`test_ksk_registry.py`、`test_ksk_mcp.py`：11 步 DAG 与新增套件

---

## 6. 测试结果（真实运行）

```
SUMMARY: PASS=18 PENDING=1 BLOCKED=7 FAIL=0
REPORT:  _reports/TEST_REPORT_20261211_010710.md
```

- 新增 `test_ksk_licensing.py`：45/45 PASS
- 新增 `test_ksk_license_degrade.py`：30/30 PASS（A–E + 替换 + 恢复）
- 新增 `test_ksk_video_60s.py`：19/19 PASS
- 受影响套件回归：`test_ksk_registry`（49 项/20 runtime）、`test_ksk_intent`（11 步）、`test_ksk_video_director`（92.9）、`test_ksk_video_e2e`（3/3）、`test_ksk_mcp`、`test_ksk_mcp_video`（真实 `tools/call` 到 `video_publish`）全部 PASS
- BLOCKED 7 项与 PENDING 1 项仍为外部前置：缺 `04_techradar/data/techradar.db`、客户端壳/规则未安装、Trae 规则路径不在本机；与本次改动无关，未被伪装成 PASS

---

## 7. 60 秒视频流水线记录

`_reports/archive/VIDEO_60S_RUN.json`（本次运行）：

| 指标 | 值 |
|---|---|
| 工作流 | `wf_20261211010819_1e6bea37` |
| 结果 | SUCCEEDED（22.9s） |
| 成片 | 60.021s / 360×640 / 31,960,890 bytes |
| 镜头数 | 15（6 个叙事节点） |
| 技术 QC | PASS |
| Editorial | 91.4/100 PASS，无硬门禁 |
| 粗剪重排 | 1 次 |
| 授权台账 | USER_OWNED 26，发布检查通过 |
| 素材来源 | 本地合成夹具，无第三方影片/音乐 |

复现：

```bash
cd /home/user/Dev/Projects/pyproject/00_skill_ku
.venv/bin/python tests/test_ksk_video_60s.py
```

---

## 8. 失败与遗留

- 本轮修复中发现的真实缺陷：`story_brief_cap` 在 catalog 为空时会回退到未过滤的 profiles，导致“全部受限”仍能选镜。已改为：显式传入空 catalog 就是空 catalog（`test_ksk_license_degrade` C 拦截）。
- `replace_assets` 最初只改任务 input，而 `$input` 从 workflow context 解析，导致替换无效。已改为更新 context（F 拦截）。
- 遗留（不影响本报告结论）：
  - `techradar.db` 仍不随仓库分发，相关旧套件保持 BLOCKED；
  - 本地 ffmpeg 构建无 drawtext，字幕烧录未启用（EDL 仍保留 `subtitle` 字段）；
  - 音乐只给 BPM/节拍/能量，不宣称调性、曲式、乐器识别；
  - `video_publish` 是门禁与报告，不接平台 API、不自动发布；
  - 视觉/ASR 仍走规则与事实统计，未接模型密钥。

---

## 9. 复现命令

```bash
cd /home/user/Dev/Projects/pyproject/00_skill_ku

# 单套
.venv/bin/python tests/test_ksk_licensing.py
.venv/bin/python tests/test_ksk_license_degrade.py
.venv/bin/python tests/test_ksk_video_60s.py

# 全量
.venv/bin/python tests/run_all.py

# 注册表 + 计划
.venv/bin/python -c "from ksk_platform.registry import CapabilityRegistry as R; print(R().validate())"

# 查看某工作流的授权台账与发布结论
.venv/bin/python -m ksk_platform.cli license <workflow_id>
```

---

## 10. Git 提交记录

- 基线：`85272e0`（2.0）
- 功能提交：`3c1ee7e473c569e2bd8bc8f059b8e14758f80e29`
  `feat(rights): 授权状态与导演流水线解耦（2.1）`
- 推送分支：`develop`
  - Gitee `origin`：`85272e0..3c1ee7e`
  - GitHub `JavaKing84/00_skiill_ku`：GitHub API 三次核验 `commits/develop` = `3c1ee7e`
  - 说明：`git ls-remote https://github.com/...` 在本机代理下出现 TLS/502 抖动，
    因此以 GitHub REST API 返回值作为推送成功的证据（不是口头声明）。
- 工作区：提交后 `git status` 干净；未推送任何视频、音频、数据库或凭据。
