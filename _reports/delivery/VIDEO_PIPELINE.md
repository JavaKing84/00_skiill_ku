# 视频生产流程（2.2）

## 1. 阶段与产物

| 阶段 | 能力 | 输入 | 输出 | 验证 |
|---|---|---|---|---|
| 素材理解 | `video.material_ingest` | 本地文件 | 镜头/音频档案、授权台账 | 每文件独立，坏文件隔离 |
| 叙事策划 | `video.story_brief` | 档案、目标、时长 | 主题/核心观点/6 或 7 节点/情绪曲线 | 节点时长合计≈目标 |
| 音乐分析 | `video.music_analyze` | 音频 | BPM/节拍/能量/段落；`edl_bgm` | 授权不足则不入片 |
| 选镜 | `video.shot_select` | catalog + brief | 逐段评分/理由/证据 | 无镜头 → gap |
| Storyboard | `video.storyboard` | selection + brief + 节拍 | Storyboard + EDL | EDL 校验；节拍吸附 |
| 粗剪 | `video.rough_cut` | EDL | 低清 mp4 + 联系表 | Editorial 核心 ≥64/80 |
| 重剪（可选） | `video.review_revise` | 结构化反馈 | 新 EDL/Storyboard | 校验失败回退 |
| 精剪 | `video.final_render` | EDL | final.mp4 | 与 EDL 一致 |
| 技术 QC | `video.technical_qc` | 成片 | PASS/FAIL + findings | 编码/画幅/黑屏/静音/冻结 |
| Editorial QC | `video.editorial_qc` | EDL/QC/档案 | 100 分 + 问题清单 | 硬门禁优先 |
| 交付 | `video.package` | 产物 | manifest + 报告 | 哈希可复核 |
| 发布检查 | `video.publish_check` | EDL + 台账 | `publish_allowed` | 逐素材/逐音乐 |

产物目录：`.ksk/workspaces/<workflow_id>/01_materials … 11_publish`。

## 2. 导演逻辑（真实实现部分）

- **主题/结构**：`story.py` 按 video_type 生成 6（montage）/7（interview/promo）节点，
  每节点有目标时长、情绪、目的。
- **情绪曲线**：frame 亮度/运动/景别标签 → intensity 排序，形成焦虑→释放的走向；
  不宣称语义情感识别。
- **选镜**：`selector.py` 打分 = 叙事相关性 0.30 + 视觉匹配 0.22 + 情绪匹配 0.16 +
  质量 0.12 + 连续性 0.08 + 时长 0.06 + 重复惩罚；逐段输出 reason/evidence。
- **连续性**：亮度跳变、同源相邻、景别单调等检查；结果进入 Editorial。
- **节奏**：按节点目标时长选段；有节拍网格时把剪切点吸附到 ±0.18s（不破坏总时长）。
- **音乐**：BPM/节拍/能量分段由 numpy 计算；授权允许时写入 `edl.bgm`，否则只保留分析。
- **开头/结尾**：首段优先高显著度，末段保留 fade_out；由 story brief 约束。
- **可解释**：EDL 每段含 `reason`、`score`、`score_breakdown`、`evidence`。

## 3. Editorial 100 分

叙事 25 / 镜头相关性 20 / 连续性 20 / 节奏 15 / 声音 10 / 技术 10。
80 分建议通过；硬门禁（技术错误、叙事断裂、对白词中被切）优先。
授权**不参与**评分；发布由 `publish_check` 独立判定。

## 4. 60 秒真实记录（合成自有素材）

`_reports/archive/VIDEO_60S_RUN.json`：

- 60.021s / 360×640 / 15 段 / 6 节点
- 技术 QC PASS，Editorial 91.4，粗剪重排 1 次，发布检查通过
- 素材：本地合成夹具，USER_OWNED，无第三方影片/音乐

## 5. 未完成

- 语义级视频理解（人物/动作/场景分类）未接入模型；当前是统计 + 规则。
- 字幕烧录依赖 drawtext，本机 ffmpeg 构建缺该滤镜，未启用。
- 没有自动生成配乐/语音；音乐只做分析与卡点。
- 多人对话的说话人分离未实现。
