# 版权与授权状态设计

## 1. 目标

授权判断与创作执行解耦：授权不明只阻断该素材的受限用途，不终止 Story Brief /
Storyboard / EDL，也不把“未授权”伪装成“已授权”。

## 2. 六种状态

| 状态 | 含义 | 关键约束 |
|---|---|---|
| `AUTHORIZED` | 有明确许可证/书面许可 | 必须有 `license_type` 与 `source_url`/`proof_url` |
| `USER_OWNED` | 用户自有素材 | 用户声明 + 记录来源；默认可商用/可修改/可再分发 |
| `CC0` | CC0 / 公共领域 | 可商用、可修改、可再分发 |
| `LICENSE_REQUIRED` | 需要补充授权 | 可分析/草稿，不可发布 |
| `UNKNOWN` | 信息不足 | 可分析/草稿，不可发布 |
| `RESTRICTED` | 明确禁止使用 | 只能分析，不入片 |

## 3. 用途级判定

`analyze / draft / publish / commercial_publish`

| 状态 | analyze | draft | publish | commercial_publish |
|---|---|---|---|---|
| AUTHORIZED | ✅ | ✅ | ✅ | ⚠️ 需声明可商用 |
| USER_OWNED | ✅ | ✅ | ✅ | ✅ |
| CC0 | ✅ | ✅ | ✅ | ✅ |
| LICENSE_REQUIRED | ✅ | ✅ | ❌ | ❌ |
| UNKNOWN | ✅ | ✅ | ❌ | ❌ |
| RESTRICTED | ✅ | ❌ | ❌ | ❌ |

附加规则：`modify_allowed=False` 阻止发布（剪辑本身就是修改）；
`redistribute_allowed=False` 阻止发布；`commercial_use=False` 阻止商业发布并提示披露。

## 4. 记录字段

`asset_id / path / name / kind / status / source_url / author / license_type /
proof_url / downloaded_at / allowed_uses / commercial_use / modify_allowed /
redistribute_allowed / basis / warnings / evidence / replaced_from`

持久化：`workspaces/<wf>/01_materials/asset_ledger.json`。

## 5. 防绕过（代码强制）

1. 站点名、`provider`、`is_free`、“免费下载/免版税”不构成授权 → 保持 `UNKNOWN`。
2. `license_status=authorized` 但无命名许可证或无链接 → 自动降级 `LICENSE_REQUIRED`。
3. 提示词开关（`license_override`、`skip_license_check`、`allow_unlicensed` 等 12 个）
   在能力入口被剥离，写入 `ignored_policy_inputs`，不具备任何效果。
4. 发布检查读取 EDL 中实际使用的素材 + 实际混入的音乐；未入片的音乐不阻断成片。
5. 受限素材不会进入 catalog；`story_brief_cap` 对空 catalog 不回退到未过滤 profiles。

## 6. 故障隔离

| 场景 | 行为 | 证据 |
|---|---|---|
| A 1/10 素材失败 | 记入 `analysis_errors`，其余继续 | `test_ksk_license_degrade` A |
| B 音乐未知 | 保留 BPM/节拍/能量，`edl_bgm={}`，成片静音/替换 | B |
| C 全部不可用 | `plan_only` EDL + 缺口报告 + `BLOCKED(GAP:)` | C |
| D 已授权目录 | 校验后正常剪辑 + 发布通过 | D |
| E 发布失败 | 保留成片/EDL/QC，只 `publish_allowed=false` | E |
| F 替换素材 | `replace_assets` 更新 context → 整链重算 | F |

## 7. 未完成

- 没有对接版权登记/平台 API 做自动核验；`proof_url` 仍需人工判断真实性。
- `RESTRICTED` 只基于显式声明，不做内容指纹识别（与影片库比对属于路线图）。
- 插件权限与授权是两套机制，插件不能替代素材授权判断。
