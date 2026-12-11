# PHASE2 执行日志

## 2026-12-11 · 基线审计

命令与结果：

```text
git branch --show-current   -> develop
git status --porcelain      -> 空（工作区干净）
git log -5 --oneline        -> 4dd6f22 / aa937b8 / 32eda9e / 3c1ee7e / 85272e0
git rev-parse HEAD          -> 4dd6f22c351eb3f02076a78dce0aa977b8731bf1
git ls-remote origin develop-> 4dd6f22c351eb3f02076a78dce0aa977b8731bf1
tests/test_*.py             -> 29 个
最新测试报告                 -> _reports/TEST_REPORT_20261211_013513.md
```

环境能力：

```text
bwrap     : /usr/bin/bwrap，--unshare-net 实测成功
unshare -n: 失败（Operation not permitted）
docker    : 可用
ffmpeg    : 系统无；imageio-ffmpeg 7.0.2
drawtext  : 0（该构建不含 drawtext）
python    : 3.12.3
```

判断：

- 历史报告的 PASS 22 / BLOCKED 7 与当前仓库一致；工作区无用户未提交修改。
- 不创建新分支：当前 develop 干净且与远端同步；后续按模块提交。
- 本轮先做 P0，再做 P1/P2，最后 P3/P4 与文档。

## 2026-12-11 · P0 Coding Agent Runtime

- 完成内容：工具注册表、路径 jail、权限/审批、run/step/event 持久化、状态机、
  Plan→Act→Observe→Evaluate→Replan、预算/超时、取消、恢复、幂等编辑。
- 修改文件：`ksk_platform/agent/{__init__,tools,state,runtime}.py`、
  `tests/test_ksk_agent_{tools,runtime,control}.py`。
- 测试：`test_ksk_agent_tools` 25 PASS；`test_ksk_agent_runtime` 13 PASS；
  `test_ksk_agent_control` 12 PASS。
- 失败与修复：`finish` 未记录 step → 补 step；同尺寸编辑 + 同秒 mtime 导致
  `.pyc` 过期，测试误判 → 跑测试前清理 `__pycache__` 并禁用字节码写入。
- 未完成：没有真实 LLM 驱动（无凭据）；ScriptedModel 仅作测试替身，未宣传为自主开发。

## 2026-12-11 · P1 插件沙箱

- 完成内容：`sandbox.py`（bwrap 默认、subprocess 降级）、插件能力经 Executor 自动沙箱化。
- 修改文件：`ksk_platform/sandbox.py`、`ksk_platform/executor.py`、
  `ksk_platform/plugins.py`、`tests/test_ksk_sandbox.py`。
- 测试：sandbox 13 PASS；plugin_sdk 16 PASS（DAG 中运行示例插件）。
- 失败与修复：相对导入 `..sandbox` 越级 → 改为 `.sandbox`；工作区被误设只读 → 工作区始终 rw。
- 未完成：外部命令未过滤、同 UID、无 seccomp；文档明确不宣称这些已实现。

## 2026-12-11 · P2 视频语义层

- 完成内容：`video/semantics.py`，语义字段 provenance/confidence/status；
  `material_ingest` 接入；`selector` 仅对 OBSERVED 加语义分。
- 修改文件：`ksk_platform/video/{semantics,pipeline,selector}.py`、
  `tests/test_ksk_video_semantics.py`。
- 测试：14 PASS；video_director 92.9、video_e2e 3/3 回归通过。
- 未完成：无视觉模型，真实语义观察 BLOCKED；接口与 FakeVision 已验证三条路径。

## 2026-12-11 · P3 学院模型

- 完成内容：复测 A/B；新增能力矩阵脚本；证据落盘。
- 结果：A/B 本轮 TCP 均可达、`/v1/models` 均 401；无 `KSK_QWEN_*` 密钥，
  12 项能力全部 `BLOCKED_AUTH`。
- 修改文件：`scripts/college_model_matrix.py`、
  `_reports/delivery/evidence/{COLLEGE_MODELS_PROBE,COLLEGE_MODEL_CAPABILITY_MATRIX}.json`。
- 未完成：认证后能力；不伪造。

## 2026-12-11 · P4 控制台 / 历史阻塞 / CI

- 控制台：`webui.py` 增加 Token 鉴权、root 白名单、创建/取消/批准、事件接口；
  `tests/test_ksk_console.py` 16 PASS。
- 历史阻塞：
  - drawtext：安装系统 ffmpeg 6.1.1（含 drawtext）+ Noto CJK；新增
    `tests/test_ksk_subtitles.py` 3 PASS；
  - 顺带修复 render.py 无音轨 `apad` 无限补音挂起、静音 loudnorm NaN 两个真实 Bug；
  - techradar.db：外部业务数据，仓库不含；保持 BLOCKED_DATA，未造假库。
- CI：`.github/workflows/ci.yml`（编译 + 注册表校验 + 全量测试 + artifact），
  本地等价流程已跑通。
- CI 首轮真实结果：**FAIL 10**。拉取 artifact 定位到根因：GitHub runner 没有
  ffmpeg/ffprobe，`tool_env` 在 ffprobe 缺失时整体跳过 PATH 注入，导致视频类测试
  直接 `FileNotFoundError: ffmpeg`。已修复：
  - workflow 增加 `apt-get install ffmpeg fonts-noto-cjk`；
  - `tool_env` 对 ffmpeg/ffprobe 独立降级，不再因一个缺失放弃另一个；
  - `make_video_fixtures.py` 改用 `resolve_ffmpeg()`（支持 imageio 兜底）；
  - 推送 `1150913` 触发第二轮。
- 未完成：第二轮 CI 结果待平台执行后核验；GitHub 标签推送因鉴权失败未同步
  （Gitee 标签存在；分支已同步）。

## 后续每阶段模板

```text
### <阶段>
- 完成内容：
- 修改文件：
- 测试命令：
- 结果：PASS/FAIL/BLOCKED（数字）
- 失败与修复：
- 未完成：
- 下一步：
```
