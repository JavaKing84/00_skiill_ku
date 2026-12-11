# 视频语义流水线

## 1. 五层结构

| 层 | 内容 | 来源 | 状态标识 |
|---|---|---|---|
| 媒体事实 | 时长/分辨率/帧率/切点/亮度/运动 | ffmpeg + numpy | 事实，不叫语义 |
| 语义观察 | 场景/人物/动作/环境/情绪 | **仅视觉模型** | `observed / unobserved / error` + provenance |
| 叙事理解 | 镜头职责/节奏/连续性 | 导演规则 | 规则推断 |
| 剪辑决策 | 选镜/顺序/时长/转场/配乐 | selector + storyboard | 评分 + 理由 |
| 执行质检 | EDL/渲染/技术 QC/Editorial | render + QC | PASS/FAIL |

## 2. 语义观察结构

```json
{
  "status": "OBSERVED | PARTIAL | UNOBSERVED | ERROR",
  "provider": "fake_vision",
  "shots": {
    "clip:S01": {
      "status": "OBSERVED",
      "provenance": "vision_model",
      "model": "fake-vision-v1",
      "confidence": 0.72,
      "description": "雨夜城市街道，人物奔跑",
      "subjects": ["人物", "街道"],
      "actions": ["奔跑"],
      "setting": "城市街道",
      "emotion": "紧张"
    }
  },
  "counts": {"observed": 1, "unobserved": 0, "error": 0}
}
```

- 没有视觉 Provider：每个镜头 `UNOBSERVED`，字段为 `null`，`reason` 说明缺什么；
- Provider 报错：状态 `ERROR`，不生成替代描述；
- 只有 `OBSERVED` 才参与选镜加分（最多 +8），并在 reason 里写“语义命中”。

## 3. 接入点

- `video.material_ingest`：对每个 profile 调 `analyze_semantics`；
  Provider 来源：`ctx.extras["vision_provider"]`，或 `KSK_VISION_ENABLED=1` 时的
  `RouterVisionProvider`（`vision.image` 路由，当前无可用多模态模型）。
- `catalog` 镜头携带 `semantic`，`selector.score_shot` 读取。
- 报告 `materials.json` 的 `summary.semantics` 记录状态与计数。

## 4. 真实能力边界（2026-12-11）

- 未配置视觉模型：**所有语义字段 UNOBSERVED**；
- 现有“抽帧 + 亮度/运动/清晰度”只作为媒体事实与规则标签，**未**包装成理解；
- 视觉 Provider 接口已实现，用 `FakeVision` 验证了 OBSERVED/ERROR/UNOBSERVED 三条路径；
- 学院模型是否支持图片输入未验证，因此 `models.yaml` 中两个 qwen 模型
  `supports_vision: false`。

## 5. 验证

`tests/test_ksk_video_semantics.py`（14 项）覆盖：

- 无 Provider → UNOBSERVED、字段为空；
- Fake Provider → OBSERVED、provenance/model/confidence 正确；
- Provider 失败 → ERROR，不编造；
- 选镜：OBSERVED 分数与原因优于 UNOBSERVED；
- 通过 `material_ingest` 用真实 2 秒视频验证 catalog 携带语义。
