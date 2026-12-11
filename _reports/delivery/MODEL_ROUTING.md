# 模型接入与路由（双学院模型）

## 1. 配置（只从环境变量读）

```bash
KSK_QWEN_PRIMARY_BASE_URL=http://202.204.64.234:11434/v1
KSK_QWEN_PRIMARY_API_KEY=...        # 不写入任何文件
KSK_QWEN_PRIMARY_MODEL=qwen3.8-27b

KSK_QWEN_FALLBACK_BASE_URL=http://59.65.232.180:18000/v1
KSK_QWEN_FALLBACK_API_KEY=...
KSK_QWEN_FALLBACK_MODEL=qwen3.6-35b-a3b
```

`ksk_platform/config/models.yaml` 已登记 `qwen_primary` / `qwen_fallback`，并接入
`text.easy / text.planning / text.code / text.doc / text.summarize` 路由。
**模型名称不参与能力判断**：只有实测通过的能力才会被记录为可用。

## 2. 路由与降级

```
按 route 顺序：
  1) 无 base_url 或无 API key → 跳过（不会假装调用成功）
  2) 请求（provider.timeout_sec，主 90s / 备 60s）
  3) 超时 / 非 2xx / JSON 解析失败 / 空 choices → 下一个候选
  4) 全部失败 → local_handler（规则结果）→ 仍无 → ModelUnavailable
```

每次调用记录：provider、model、tokens、latency、是否 fallback、错误摘要；
不记录完整提示词。`model_cache` 可关闭（`use_cache=False`）。

## 3. 实测结果（2026-12-11，本机）

证据：`_reports/delivery/evidence/COLLEGE_MODELS_PROBE.json`

| 服务 | DNS | TCP | HTTP | 结论 |
|---|---|---|---|---|
| A `202.204.64.234:11434` | 直连 IP | 可达 | `GET /v1/models` → **401**（无凭据） | 服务在线，**待凭据**完成认证与能力矩阵 |
| B `59.65.232.180:18000` | 直连 IP | **超时** | 未发出 | 当前网络不可达；无法判断服务状态 |

- 环境中**没有** `KSK_QWEN_*` 密钥，因此“基础文本/JSON/流式/工具调用/长上下文/并发”
  等认证后测试全部 **BLOCKED**，未伪造结果。
- 401 证明 A 的 HTTP 服务与鉴权存在，但**不等于**模型能力可用。

## 4. 能力矩阵（未认证 → BLOCKED；已用本地假服务验证路由逻辑）

| 能力 | 状态 | 说明 |
|---|---|---|
| 超时切换 | PASS（假服务） | `test_ksk_college_models` 0.3s 超时 → fallback |
| 401 切换 | PASS（假服务） | HTTP 阶段失败 → 下一候选 |
| JSON 输出透传 | PASS（假服务） | `response_format=json_object` 原样保留 |
| 全失败降级 | PASS（假服务） | 本地规则兜底，标记 fallback |
| 分阶段探测 | PASS | `stage=dns/network/http/config` |
| 真实文本/多轮/流式/工具/长上下文 | BLOCKED | 缺密钥 |
| 视觉/多模态 | **未验证** | 配置中 `supports_vision: false`；不宣称支持 |

## 5. 视觉能力

- 学院服务是否支持图片输入未知；不配置 `vision.image` 到学院模型。
- 现行视频理解：ffmpeg 抽帧 + 亮度/运动/清晰度统计 + 规则标签，NOT 语义识别。
- 若后续验证支持多模态：把抽帧结果送给模型，输出结构化镜头描述，再由导演消费；
  RTX 4060 本地视觉模型属于路线图，不在本轮声称完成。

## 6. 复现

```bash
.venv/bin/python scripts/probe_college_models.py
ksk models --probe
.venv/bin/python tests/test_ksk_college_models.py
```

`ksk models --probe` 只输出结构化状态，不打印 Key。
