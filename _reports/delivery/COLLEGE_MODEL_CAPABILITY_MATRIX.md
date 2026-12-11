# 学院模型能力矩阵（真实状态）

- 证据：`_reports/delivery/evidence/COLLEGE_MODELS_PROBE.json`
  `_reports/delivery/evidence/COLLEGE_MODEL_CAPABILITY_MATRIX.json`
- 生成：`python scripts/probe_college_models.py`、`python scripts/college_model_matrix.py`
- 凭据：环境变量 `KSK_QWEN_PRIMARY_API_KEY` / `KSK_QWEN_FALLBACK_API_KEY`
  （当前环境**未设置**，日志与文件中没有任何 Key）

## 1. 连通性（2026-12-11 复测）

| 服务 | DNS | TCP | HTTP | 结论 |
|---|---|---|---|---|
| A `202.204.64.234:11434`（qwen3.8-27b） | PASS（IP 直连） | PASS | **401 Unauthorized** | 服务在线，缺凭据 |
| B `59.65.232.180:18000`（qwen3.6-35b-a3b） | PASS | PASS（本轮可达；首轮曾 TCP 超时） | **401 Unauthorized** | 服务在线，缺凭据 |

网络可达性存在波动（首轮 B 超时，复测可达），因此探测脚本每次重新记录 DNS/TCP/HTTP 阶段。

## 2. 能力矩阵

| 能力 | A | B | 说明 |
|---|---|---|---|
| text_generation | BLOCKED_AUTH | BLOCKED_AUTH | 无 Key |
| multi_turn | BLOCKED_AUTH | BLOCKED_AUTH | |
| system_prompt | BLOCKED_AUTH | BLOCKED_AUTH | |
| json_output | BLOCKED_AUTH | BLOCKED_AUTH | |
| long_context | BLOCKED_AUTH | BLOCKED_AUTH | |
| stream | BLOCKED_AUTH | BLOCKED_AUTH | |
| tools | BLOCKED_AUTH | BLOCKED_AUTH | 是否支持 function calling 未知 |
| timeout | BLOCKED_AUTH | BLOCKED_AUTH | 路由层超时已用本地假服务验证 |
| error_handling | BLOCKED_AUTH | BLOCKED_AUTH | 目前只观测到 401 |
| chinese_code | BLOCKED_AUTH | BLOCKED_AUTH | |
| code_fix | BLOCKED_AUTH | BLOCKED_AUTH | |
| planning | BLOCKED_AUTH | BLOCKED_AUTH | |

**不允许**把 401 或 HTTP 200 解读为“模型能力通过”。填入 Key 后运行矩阵脚本，
只有真实调用成功的能力才会写 PASS。

## 3. 路由层已验证的部分（不依赖学院凭据）

`tests/test_ksk_college_models.py` 用本地真实 HTTP 服务验证：

- 主模型 0.3s 超时 → 备用模型，记录 fallback；
- 主模型 401 → 下一候选；
- JSON 输出透传；
- 全部失败 → 本地规则兜底；
- 探测区分 `config / dns / network / http`；
- 全失败且无本地兜底 → `ModelUnavailable`（不会伪造回答）。

## 4. 视觉

两个学院模型 `supports_vision: false`，因为未做过多模态实测。
视频语义层因此返回 `UNOBSERVED`，未把文本模型伪装成视觉模型。

## 5. 下一步（拿到凭据后）

```bash
export KSK_QWEN_PRIMARY_API_KEY=...
export KSK_QWEN_FALLBACK_API_KEY=...
.venv/bin/python scripts/probe_college_models.py
.venv/bin/python scripts/college_model_matrix.py
ksk models --probe
```

矩阵脚本会覆盖 `COLLEGE_MODEL_CAPABILITY_MATRIX.json`，并给出 PASS/FAIL/UNSUPPORTED
的真实分布。
