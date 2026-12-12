# 01_crawler 脚本参数参考（由 scripts/*.py 自动提取）

> 本文件由脚本的 argparse 定义自动生成，**以代码为准**。
> 生成时间：2026-12-13（新增 stealth_fetch.py）。修改脚本参数后请重新生成本文件，避免文档与实现漂移。

## `build_platform_matrix.py`

build_platform_matrix.py — 汇总 probe_site / probe_logged_in 结果，生成平台兼容矩阵。

| 参数 | 说明 | 备注 |
|---|---|---|
| `--in-dir` |  |  |

## `extract_article.py`

extract_article.py — 正文抽取（可降级三引擎）。

| 参数 | 说明 | 备注 |
|---|---|---|
| `--url` |  |  |
| `--file` |  |  |
| `--engine` |  | 可选值: auto / trafilatura / readability / builtin；默认: `auto` |
| `--out` |  |  |
| `--json` |  |  |

## `probe_logged_in.py`

probe_logged_in.py — 使用用户本机已登录的浏览器配置做**授权范围内**的可访问性探测。

| 参数 | 说明 | 备注 |
|---|---|---|
| `--site` |  | 必填 |
| `--profile` |  | 必填 |
| `--headless` |  | 开关 |
| `--out` |  |  |

## `stealth_fetch.py`

stealth_fetch.py — 三层栈命令行入口（引擎降级 + 挑战识别 + 打码/点击/人工）。

| 参数 | 说明 | 备注 |
|---|---|---|
| `--url` | 目标 URL（与 --file 二选一） |  |
| `--file` | 本地 HTML 文件（离线复现用） |  |
| `--engine` | auto / cloakbrowser / patchright / camoufox / playwright | 默认取 `KSK_STEALTH_ENGINE` 或 `auto` |
| `--solver` | auto / click / human / twocaptcha / capsolver / nopecha | 默认取 `KSK_STEALTH_SOLVER` 或 `auto` |
| `--headed` | 显示浏览器窗口（点击与人工接管必需） | 开关 |
| `--profile` | 持久化 user-data-dir（复用登录态） |  |
| `--proxy` | http://host:port | 默认取 `SKILLKIT_PROXY` |
| `--locale` | 浏览器语言 | 默认 `zh-CN` |
| `--timeout-ms` | 单次导航超时 | 默认 45000 |
| `--max-rounds` | 挑战处理最大轮数 | 默认 3 |
| `--challenge-wait` | 托管挑战等待秒数 | 默认 20.0 |
| `--human-timeout` | 人工接管最长等待秒数 | 默认 180.0 |
| `--solve-timeout` | 打码 API 等待秒数 | 默认 180.0 |
| `--no-extract` | 只落 HTML/截图，不抽正文 | 开关 |
| `--extract-engine` | 可选值: auto / trafilatura / readability / builtin | 默认 `auto` |
| `--out` | 输出目录 | 默认 `.ksk/workspaces/stealth` |
| `--json` | 完整报告写入该 JSON 路径 |  |
| `--ledger` | 覆盖账本路径 | 默认 `.ksk/stealth/attempts.jsonl` |
| `--status` | 只打印内核/求解器可用性，不采集 | 开关 |

退出码：`0` OK / `3` BLOCKED 或 EMPTY（缺 key、被拦、人工超时）/ `2` FAILED / `1` 参数错误。

## `probe_site.py`

probe_site.py — 网站公开可访问性与数据结构探测（P0 情报层的可执行实现）。

| 参数 | 说明 | 备注 |
|---|---|---|
| `--url` |  | 必填 |
| `--api` | 按 JSON 接口探测 | 开关 |
| `--out` |  |  |
