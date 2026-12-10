---
name: 03-video-pipeline
description: 视频导演与成片生产（Story Brief → 选镜 → Storyboard/EDL → 粗剪 → 精剪 → 技术/Editorial 双 QC）。当用户要求剪辑视频、把素材做成成片、宣传片/人物故事/纪录片/科普/混剪、复刻参考视频节奏、添加字幕/花字/配音/BGM/转场、输出 9:16 16:9 1:1 画幅、批量剪辑、压缩导出、检查黑屏无声损坏、生成发布预览时触发。
version: 2.0.0
triggers: [剪辑, 成片, 宣传片, 人物故事, 纪录片, 混剪, 分镜, 故事板, 参考视频, 字幕, 花字, 配音, BGM, 转场, 画幅, 竖屏, 批量剪辑, 压缩导出, 成片质检, 黑屏, 无声, 发布预览]
not_triggers: [只分析视频内容, 只下载视频, 视频生成技术研究, 纯图片修图, 只讨论剪辑理论, 普通问答]
entry: ../../../03_video/SKILL.md
scripts_dir: ../../../03_video/scripts
runtime: ../../../ksk_platform/video
executor: ../../../ksk_platform/video/pipeline.py + ../../../03_video/scripts/montage_edit.py
---

# 03-video-pipeline 2.0

跨客户端标准入口。业务规则以 [`03_video/SKILL.md`](../../../03_video/SKILL.md) 为唯一来源；
创作决策由 `ksk_platform/video/` 的导演引擎执行，渲染复用 `03_video/scripts/` 的确定性工具。

## 路径映射

| 能力 | 实际路径 |
|---|---|
| 业务规则（canonical） | `../../../03_video/SKILL.md` |
| 导演引擎（Story/选镜/EDL/QC） | `../../../ksk_platform/video/` |
| 渲染 / 质检脚本 | `../../../03_video/scripts/` |
| 统一运行时 / MCP | `../../../ksk_platform/`、`scripts/ksk-mcp` |
| 素材与 BGM 许可台账 | `../../../03_video/assets/BGM_LICENSES.json` |

## 首选调用（不要手动拼几十个脚本）

```bash
# 完整导演链路（CLI）
scripts/ksk video produce "制作30秒竖屏科技产品宣传片，突出快和省" \
  --materials a.mp4 b.mp4 c.mp4 --duration 30 --aspect 9:16 --video-type promo

# 只分析素材
scripts/ksk video analyze --materials a.mp4 b.mp4

# 任务状态 / 恢复
scripts/ksk status --workflow <workflow_id>
scripts/ksk resume <workflow_id> --retry-failed
```

Trae 中通过 MCP 工具调用：`ksk_video_produce`、`ksk_video_analyze`、`ksk_status`、`ksk_resume`。

## 强制流程与门禁

```text
素材理解 → Story Brief → 可解释选镜 → Storyboard → EDL
→ 低清粗剪 + 联系表 + 连续性/Editorial 门禁
→ 正式渲染 → 技术 QC → Editorial QC → 交付清单
```

- 粗剪不合格自动重排（最多 2 次），不得用转场/滤镜掩盖。
- 渲染逐段必须与 EDL 一致；不一致拒绝交付。
- 技术 QC FAIL、严重叙事断裂、对白词中被切、素材授权未确认 → 禁止交付。
- Editorial 100 分制（叙事 25 / 相关 20 / 连续 20 / 节奏 15 / 声音 10 / 技术 10），建议 80 分通过线。
- 自动评分不是人类审美判断；交付前必须人工看片。

## 硬约束

- 必须实际调用运行时/脚本，禁止只给方案。
- 成片必须用 ffprobe + `video_qc.py` 校验，不能只看返回码。
- 无视觉模型时，画面语义/景别/情绪必须 UNKNOWN，不得编造。
- 无词级 ASR 时，对白切点检查必须 UNKNOWN，不得伪造 PASS。
- 真实公开发布须逐次人工批准；默认 dry-run。
- BGM 必须登记在 `BGM_LICENSES.json`，版权不明不得使用。
