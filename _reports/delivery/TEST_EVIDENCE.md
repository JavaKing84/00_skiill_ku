# Phase 2 测试证据

## 1. 全量

```
SUMMARY: PASS=30 PENDING=0 BLOCKED=7 FAIL=0
REPORT:  _reports/TEST_REPORT_20261211_152740.md
```

37 个套件：30 真实通过、7 个因缺少本地业务库/客户端前置而 BLOCKED（不是失败），
0 FAIL。`BLOCKED` 不计入 PASS。

状态语义：PASS=真实断言通过；FAIL=代码/断言失败；BLOCKED=缺外部数据/系统能力，
未执行断言；PENDING=已知暂缓；UNSUPPORTED 仅用于模型能力矩阵。

## 2. 新增套件（本轮）

| 套件 | 断言 | 覆盖 |
|---|---|---|
| `test_ksk_agent_tools.py` | 25 | schema、路径越权、权限、幂等编辑、测试、git、审批 |
| `test_ksk_agent_runtime.py` | 13 | 真实 Bug 修复（含一次失败迭代）、假成功拒绝、无模型、恢复 |
| `test_ksk_agent_control.py` | 12 | 审批、协作取消、超时、PARTIAL_SUCCESS、非法状态 |
| `test_ksk_sandbox.py` | 13 | bwrap 读写边界、断网、超时、崩溃隔离、健康声明 |
| `test_ksk_video_semantics.py` | 14 | UNOBSERVED/OBSERVED/ERROR、provenance、选镜加分、真实素材接入 |
| `test_ksk_console.py` | 16 | 鉴权、root 白名单、创建/轮询/取消/审批、无 Token 泄漏 |
| `test_ksk_subtitles.py` | 3 | 系统 ffmpeg drawtext + Noto CJK 真实烧录 |

回归：`test_ksk_video_director`（92.9）、`test_ksk_video_e2e`（3/3）、
`test_ksk_plugin_sdk`（16）、`test_ksk_mcp`、`test_ksk_mcp_video`、`test_ksk_60s`。

## 3. 真实运行记录（摘要）

- Agent E2E：临时项目 `calc.add` 第一次改错 → unittest FAIL → 根据 traceback 修正 →
  PASS → git diff → SUCCEEDED；步骤与事件全部落 SQLite。
- 沙箱：写项目根 `EROFS`；读 `/etc/shadow` 不存在；默认网络连接失败；授予 network 后成功；
  慢插件 1s 超时被终止；崩溃只返回 `plugin_error`。
- 控制台：无 Token 401；越界 root 403；慢任务取消后状态 CANCELLED；删除审批需
  `{"confirm": true}`。
- 字幕：`render.py` 烧录中文成功（1.208s 输出，11820 bytes），并修复了 `apad`
  无限补音挂起与静音 loudnorm NaN 两个真实 Bug。
- 学院模型：A/B 均 TCP 可达、`/v1/models` 401；无 Key，矩阵 12 项全部 `BLOCKED_AUTH`。

## 4. 历史 BLOCKED 处理

| 项 | 结论 |
|---|---|
| drawtext | 已解决：安装系统 ffmpeg 6.1.1 + Noto CJK，字幕测试 PASS |
| techradar.db | 仍 BLOCKED_DATA：仓库不含业务库；拒绝生成伪数据；需官方 dump/采集凭据 |
| 客户端壳/规则未安装 | 仍 BLOCKED：环境前置，不伪装 |

## 5. 未覆盖

- 真实 LLM 驱动的 Agent 行为（无凭据）
- 真实视觉模型语义（无模型）
- 多租户沙箱/外部命令过滤（未实现）

## 6. GitHub Actions

- 首轮（`04a897a`）：**FAIL 10**。artifact 定位根因：runner 无 ffmpeg/ffprobe，
  `tool_env` 因 ffprobe 缺失整体跳过 PATH 注入。
- 修复：workflow 安装 `ffmpeg` + `fonts-noto-cjk`；`tool_env` 对 ffmpeg/ffprobe
  独立降级；夹具改用 `resolve_ffmpeg()`。
- 第二轮（`1150913`，run `48738111729`）：**completed success**，
  artifact 统计 `PASS 29 / BLOCKED 8 / FAIL 0`。8 个 BLOCKED 中：
  - 7 个为缺少 `techradar.db`/客户端壳等外部前置；
  - `test_ksk_sandbox` 因 GitHub runner 无 bwrap 返回 BLOCKED_SYSTEM（本地 bwrap 环境为 PASS）。
  这证明 CI 能真实执行，且没有用 BLOCKED 冒充 PASS。
