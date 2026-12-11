# 演示操作手册

> 三个演示都有真实执行记录；没有实现的场景明确标注，不做假演示。

## 演示一：60 秒视频主链（导演 → EDL → 成片 → 双 QC → 发布检查）

```bash
cd /home/user/Dev/Projects/pyproject/00_skill_ku
.venv/bin/python tests/test_ksk_video_60s.py
```

记录：`_reports/archive/VIDEO_60S_RUN.json` + `_reports/TEST_REPORT_*.md`

可展示点：

- 15 个镜头、6 个叙事节点，每段有 `reason/score/evidence`
- 粗剪门禁 → 自动重排 1 次 → 精剪
- 技术 QC PASS、Editorial 91.4、发布检查通过
- 中途查看产物：`ls .ksk/workspaces/<wf>/`

```bash
ksk status <wf>
ksk license <wf>
```

## 演示二：第三方插件进入真实 DAG

```bash
ksk plugins sdk
.venv/bin/python tests/test_ksk_plugin_sdk.py
```

可展示点：

- `ksk_plugins/demo_text_stats/plugin.yaml` 无需修改核心代码即可注册
- 插件能力通过 `WorkflowRunner + CapabilityExecutor` 真实执行并落盘
- 故意制造的四种错误（API 版本、缺依赖、禁用、遮蔽核心）都有明确输出

## 演示三：故障隔离与恢复

### 3.1 素材授权故障

```bash
.venv/bin/python tests/test_ksk_license_degrade.py
```

同一次运行覆盖：

1. 1/10 素材损坏 → 其余继续
2. 音乐未知 → 分析保留、不入片
3. 全部受限 → plan-only + 缺口报告 + BLOCKED
4. 已授权目录 → 正常剪辑 + 发布通过
5. 未授权草稿 → 出片但发布阻断
6. 受限 → 替换为自有素材 → 恢复成功
7. 断点恢复

### 3.2 模型主备切换

```bash
.venv/bin/python tests/test_ksk_college_models.py
ksk models --probe
```

可展示点：0.3s 超时 → 备用模型；401 → 下一候选；全部失败 → 本地规则；
探测区分 `dns/network/http/config`，不把 401 说成“模型不可用”。

### 3.3 操作看板

```bash
ksk serve --port 8787
# 浏览器打开 http://127.0.0.1:8787
```

只读展示：工作流、任务 DAG 状态、失败节点、BLOCKED 原因；JSON：`/api/workflows`。

## 演示四（未完成）：复杂软件开发任务

项目当前**没有** Coding Agent 的 runtime 能力，不能真实演示“Planner 拆分 → 改代码 →
跑测试 → 交付”。路线图中列为第一优先级，不在此伪造。

## 演示环境

- Ubuntu 24.04 / Python 3.12.3 / `.venv`
- ffmpeg 由 imageio-ffmpeg 提供（无 drawtext）
- 学院模型：A 服务在线但无凭据（401）；B 网络不可达（TCP 超时）
