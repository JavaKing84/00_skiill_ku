---
name: stealth-stack
id: WS-09
title: 三层反检测栈（内核 / 识别 / 打码）
type: playbook
version: 1.0.0
phase: [P1, P2, P3, P4]
triggers: [验证码, 人机验证, Turnstile, reCAPTCHA, hCaptcha, 极验, 滑块, Cloudflare 拦截, CDP 检测, 403, 打码, 反检测, 无头被识别]
use_when: 已定性为"验证/指纹层拦截"，且目标站允许自动化访问；需要把通过率从"偶发成功"提升到"可工程化"
skip_when: 数据在 XHR/API 里（回 SKILL.md P0，别上浏览器）；或拦截在 IP/ASN 层（换指纹无效）
outputs: [引擎选择结论, 挑战类型判定, 打码后端与成本, 端到端可运行命令, 覆盖率与死区清单]
next: [WS-01, WS-02, WS-03, WS-05]
---

# WS-09 · 三层反检测栈

> 这篇解决的是"**已经是真内核了，还是被验证码挡住**"之后的事。
> 一句话结论：**没有任何单一插件能过"绝大多数"人机验证**；能工程化的是三层组合，
> 且必须接受"有一类题面就是过不去"。

---

## 0. 本仓库里的实现位置（先看这个，别重写）

| 层 | 代码 | 能力 id | CLI |
|---|---|---|---|
| 引擎（内核） | `ksk_platform/stealth/engines.py` | 被 `crawler.stealth_fetch` 使用 | `ksk stealth status` |
| 识别（挑战类型） | `ksk_platform/stealth/challenge.py` | 同上 | — |
| 打码（官方 API / 点击 / 人工） | `ksk_platform/stealth/solvers.py` | 同上 | — |
| 编排（导航→求解→复检→抽取） | `ksk_platform/stealth/runner.py` | `crawler.stealth_fetch` | `ksk stealth fetch URL` |
| 单脚本入口 | `01_crawler/scripts/stealth_fetch.py` | — | `python 01_crawler/scripts/stealth_fetch.py --url ...` |

**不要另建第二套**：新增需求改这里，或者给 `crawler.extract_any` 传 `stealth=force`。

---

## 1. 选型（2026-12-13 GitHub 实测 star，按"绕过能力"排序）

| 排序 | 引擎 | repo | ★ | 为什么 |
|---|---|---|---|---|
| 1 | CloakBrowser | `CloakHQ/CloakBrowser` | 35.8k | 108 处 C++ 源码级补丁（canvas/WebGL/audio/fonts/WebRTC/CDP 输入），JS 注入类检测抓不到；`humanize=True` 有鼠标曲线 |
| 2 | patchright | `Kaliiiiiiiiii-Vinyzu/patchright` | 5.4k | 直接修 Playwright 自身暴露的 CDP 特征，API 零迁移；现有脚本改 import 即用 |
| 3 | Camoufox | `daijro/camoufox` | 14.4k | Firefox 基底，天然没有 CDP 检测面；Chromium 被针对封锁时的第二条命 |
| 9 | Playwright | `microsoft/playwright` | — | 基线。目标站没有反检测时它就是最优解（依赖已装） |
| — | Chrome `--dump-dom` | 本仓库 `ksk_platform/browser.py` | — | 只能渲染，不能点击/注入；人机验证场景不可用 |

> **排序不是纯 star**：CloakBrowser star 最高且最底层；patchright 比 Camoufox 更贴合
> "Playwright 写法零迁移"。star 只是维护活跃度的代理指标，绕检能力看补丁深度。

打码后端（`solvers.py`，只走官方 API）：

| provider | 环境变量 | 单价（约） | 覆盖题面 |
|---|---|---|---|
| CapSolver | `CAPSOLVER_API_KEY` | $2/1000 | reCAPTCHA v2/v3、hCaptcha、Turnstile、FunCaptcha |
| 2Captcha | `TWOCAPTCHA_API_KEY` | $3/1000 | 上一行 + geetest/部分国产题面 |
| NopeCHA | `NOPECHA_API_KEY` | $3/1000 | reCAPTCHA、hCaptcha、Turnstile、FunCaptcha（与扩展同源） |
| 本地点击 | 无 | 0 | Turnstile 复选框（需 headed） |
| 人工接管 | 无 | 0 | 全部（弹出浏览器，人点完自动继续） |

---

## 2. 安装（三步，按需）

```bash
# ① 反检测内核：先装成本最低的 patchright
.venv/bin/pip install patchright && .venv/bin/patchright install chromium

# ② 想要更高通过率再上 CloakBrowser（源码级补丁，二进制自动下载）
.venv/bin/pip install cloakbrowser

# ③ 想换内核重试（Chromium 被针对时）
.venv/bin/pip install 'camoufox[geoip]' && .venv/bin/python -m camoufox fetch

# ④ 打码 key（任选，可不配；不配时走 click/human）
export CAPSOLVER_API_KEY=...        # 建议写进 .env，仓库已 gitignore
```

**顺序原则**：不装也能跑（`auto` 会停在 NEEDS_HUMAN 并告诉你缺什么），
装了之后同一条命令自动变强 —— 不允许"装了才敢跑"的隐藏耦合。

---

## 3. 决策树（遇到验证页时按这个走）

```
页面出现验证元素
├─ ① 先给真内核 20s：Cloudflare 托管挑战靠浏览器自己跑 JS 就能过
│    └─ ksk_platform/stealth/runner.py::_wait_for_clear
├─ ② 是 Turnstile 复选框？
│    ├─ 有显示器/headed → 本地点击（免费），点完复检
│    └─ 无头 → 跳过（点不到），直接进 ③
├─ ③ 有打码 key？
│    ├─ 有 → 按"单价 + 题面支持"选 provider → 拿 token → 注入 → 复检
│    └─ 无 → 有头就跑人工接管（human_timeout_s），无头就 BLOCKED + unblock
└─ ④ 复检仍失败 → 如实 BLOCKED，报告里带挑战类型、引擎链、unblock
```

复检（`detect_all` 再判一次）是硬要求：**注入 token 不等于通过**，
Turnstile 会在页面侧再校验一次。

---

## 4. token 注入与常见坑

`solvers.inject_token_js(challenge, token)` 做三件事：

1. 写入响应字段：`cf-turnstile-response` / `g-recaptcha-response` / `h-captcha-response`；
2. 用原生 setter + `input`/`change` 事件，让框架（React/Vue）感知到值变化；
3. 尝试触发回调（`___grecaptcha_cfg` 里的 callback、`__cfTurnstileCallback`）。

坑：

- **只 `page.fill()` 不派发事件** → 表单认为字段为空，校验不通过；
- **sitekey 抽错** → 打码 API 直接返回 `ERROR_WRONG_GOOGLEKEY`。先用 `detect()` 打印
  `challenge.sitekey` 人工核对一次，别直接拿去下单；
- **token 有 120s 有效期**（reCAPTCHA）/ 300s（Turnstile）→ 拿到就立刻注入，
  不要先写日志再注入；
- **代理 + 打码**：打码 API 解的是"从你自己的出口访问"的题面，如果反代 IP 与提交
  `pageurl` 的 IP 不一致，Turnstile 必失败。要换 IP 就用 `ProxyLess` 类任务或
  自己带 proxy 参数。

---

## 5. 覆盖率与死区（别对老板吹牛）

| 验证类型 | 三层栈表现 | 说明 |
|---|---|---|
| Turnstile 自动放行 | 稳定 | 靠引擎指纹，不是靠打码 |
| Turnstile 复选框 | headed 下较高 | 点击坐标 + 复检 |
| reCAPTCHA v2 | 高 | API 打码 |
| reCAPTCHA v3 | 中 | 打分制，靠引擎把分数抬到 0.7+（CloakBrowser 口径 0.9） |
| hCaptcha / FunCaptcha | 中高 | API 打码 |
| 极验 Geetest 滑块 | 中低 | 需视觉模型（如 `xKiian/GeekedTest`），API 成功率波动 |
| Geetest 图标/汉字点选 | 低 | 纯视觉题 |
| DataDome / PerimeterX / Akamai | 无 | 设备指纹风控，没有独立验证码可解；只能靠内核一致性 + 降频 |
| 短信/邮箱验证码、人脸、活体 | 无 | 不是爬虫层能做的事，转人工或换数据源 |

**口径**：常见英文站（Turnstile/reCAPTCHA/hCaptcha）在"引擎 + key + 合理频率"下
可以做到 80% 左右免人工；国内滑块为主的站点 50–70%；把短信/活体算进去就没有高分。

---

## 6. 可运行命令（P3 门禁用）

```bash
# 自检：本机有什么内核、什么 key、下一步缺什么
.venv/bin/python -m ksk_platform.cli stealth status

# 单页采集（auto）——失败会打印 BLOCKED + unblock
.venv/bin/python 01_crawler/scripts/stealth_fetch.py \
  --url "https://example.com/article" --json /tmp/report.json

# Turnstile 站：先点击，失败再打码
.venv/bin/python 01_crawler/scripts/stealth_fetch.py \
  --url "https://example.com" --solver click --headed

# 指定内核 + provider + 登录 profile
CAPSOLVER_API_KEY=xxx .venv/bin/python 01_crawler/scripts/stealth_fetch.py \
  --url "https://example.com" --engine cloakbrowser --solver capsolver \
  --profile "$HOME/.ksk/profiles/shop" --headed

# 走统一能力入口（DAG / MCP / Trae 同一个）
.venv/bin/python -c "
from ksk_platform.stealth.runner import stealth_fetch_cap
print(stealth_fetch_cap({'url': 'https://example.com', 'solver': 'auto'}))"
```

判定标准（P3 门禁）：**连续 3 次**都拿到同一页面且正文 ≥ 200 字符，才算打通。
1 次成功 2 次失败是运气，继续降频/换内核。

---

## 7. 账本与成本

每次尝试写 `.ksk/stealth/attempts.jsonl`（可用 `KSK_STEALTH_LEDGER` 覆盖）：

```json
{"schema":"ksk-stealth-fetch-v1","url":"https://example.com/a","status":"OK",
 "engine":"patchright","rounds":2,"solver_used":"capsolver","cost_usd":0.002,
 "chars":3412,"elapsed_ms":18420,"challenge_kinds":["turnstile"]}
```

- 只记 `scheme://host/path`，**不记 query、不记 token、不记 cookie**；
- `cost_usd` 是估算值，用于预算熔断（例如"每天 > $5 就停"），真实账单看 provider 后台；
- 账本是排障第一现场：同一站点 `solver_used` 从 `""` 变成 `capsolver`，说明
  "站点最近开始验证你了"，比看日志更快。

---

## 8. 边界（照旧，不因为有了打码就变）

- 只抓**有权访问**的数据；登录墙要用户自己在浏览器登录后用 `--profile` 复用，脚本不代填凭据；
- 不伪造身份、不轮换账号规避封禁；
- **C5 依然优先**：能降频解决就不要加打码；打码是"合法访问被误伤"时的通行证，不是加速器；
- 频率红线：同一站点并发 1、间隔 25–45s、失败指数退避。绕过检测 ≠ 可以高频。
