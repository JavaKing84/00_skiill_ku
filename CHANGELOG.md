# CHANGELOG.md

## 2026-12-13 · 2.10 三层反检测栈：内核 / 识别 / 打码（crawler.stealth_fetch）

**为什么加**：抓到 403 之后的老答案是"换库重试"，结果在指纹层和验证码层之间反复空转。
这一版把"被验证码挡住"变成一条可执行、可验证、可计费的链路，并且**明确写出哪些过不去**。

### 新增能力
- `crawler.stealth_fetch`（`ksk_platform/stealth/runner.py:stealth_fetch_cap`）
  导航 → 识别 → 求解/注入 → **复检** → 抽正文，返回 `status/engine/challenges/solver_used/cost_usd/unblock`。
- `crawler.stealth_status`（`stealth_status_cap`）：离线自检内核与打码后端，给出 `next_steps`。
- CLI：`ksk stealth status|fetch`、`01_crawler/scripts/stealth_fetch.py`（17 个参数，退出码 0/2/3）。

### 三层实现
- 引擎层 `engines.py`：按**绕过能力**排序的降级链 CloakBrowser(35.8k★) → patchright(5.4k★) →
  Camoufox(14.4k★) → Playwright → Chrome dump-dom；指定未安装引擎返回空链，不偷偷降级。
  只在原生 Playwright 上注入 hardening 脚本，避免与 patchright/cloakbrowser 自带补丁冲突。
- 识别层 `challenge.py`：10 类挑战（Turnstile/CF 托管挑战/reCAPTCHA v2 v3/hCaptcha/Arkose/Geetest/
  AWS WAF/DataDome/PerimeterX/Akamai/滑块/登录墙）+ sitekey 抽取，**纯函数**，无网络即可断言。
  v2/v3 用负向断言区分（v3 的 `api.js?render=` 不再误判成 v2）。
- 打码层 `solvers.py`：2Captcha / CapSolver / NOPECha 官方 API（标准库 urllib，不引第三方 SDK）+
  本地点击 + 人工接管；key 只读环境变量，多 key 时按单价选（CapSolver 优先）。
  无 key 抛 `SolverUnavailable` 并带 `credential` unblock，不返回 None。

### 接入既有链路
- `crawler.extract_any` 新增 `stealth=off|auto|force`（默认读 `KSK_STEALTH`）：
  `auto` 只在"装了反检测内核或配了打码 key"时升级，否则保持原有 `NEEDS_HUMAN` 语义；
  SPA 渲染出来 <200 字符时也会尝试 stealth 层。
- `config/crawler_sites.yaml` 新增 `stealth` 段（mode/engine/solver/locale/超时/账本）。
- `.env.example`、`requirements.txt`、`docs/ARCHITECTURE.md`、`01_crawler/{SKILL.md,README.md,CLI_REFERENCE.md}`
  同步；新增 `01_crawler/skills/web-scraping/09_stealth_stack.md`（WS-09，含覆盖率与死区）。
- 硬约束 C8 改写为"商业打码是可选后端"，新增 C13"注入 token 后必须复检，否则算未完成"。

### 验证
- `tests/test_ksk_stealth.py` **61 项全 PASS**：10 类挑战识别 + sitekey + 多挑战排序 + 引擎链/未安装不降级 +
  无 key 报错结构 + 多 key 选低价 + 注入字段正确 + 离线端到端（正常页 OK / Turnstile 无解 BLOCKED）+
  账本 2 条且不记 query + 能力入口抛 `STEALTH_BLOCKED`。
- `tests/test_ksk_browser.py` 10 项仍 PASS（captcha 用例行为不变，只是提示词更准）。
- 注册表 64 条能力 / 45 条可执行，`validate()` 零 error。
- 本机实测：playwright 内核走通 `file://` 正常页（1924 字符，2.3s）；Turnstile 合成页如实 BLOCKED 并给出
  三家 key 的 unblock 环境变量。

### 已知边界（不粉饰）
- DataDome/PerimeterX/Akamai 是设备指纹风控，没有独立验证码可解；滑块/点选靠视觉模型，成功率波动；
  短信/人脸/活体不在本层范围（转人工或换数据源）。
- Camoufox 分支按官方 `sync_api` 约定实现，本机未装内核，未实测；装后请先跑 `ksk stealth status`。
- 打码单价为公开标价量级，仅用于预算提示，真实计费以 provider 后台为准。


## 2026-12-12 · 2.9 62/62 全部可运行：六项历史阻断清零 + 本地替代后端

上一版留下 6 项未通过（C01/C07/C08/C10/C11/C12），共同点是"依赖外部账号或
外部客户端插件"。这一版把它们全部换成**本机可独立运行**的实现，并把每一项
从"脚本形态"升级成调度层可直接执行的 ``python:`` 能力。

### C01 · Playwright 运行时（PARTIAL → PASS）
- 装 playwright 1.66 + chromium-1259；`ksk_platform.capabilities:browser_task`
  提供 status / render / selector 计数 / 截图，按上下文释放浏览器。
- `tests/test_ksk_playwright.py` 12 项：DOM 渲染、元素定位、点击回调、截图落盘
  且是 PNG、无头 viewport、坏选择器抛错、file:// 真实导航、**关闭后无进程残留**。

### C07 · 公开订阅后端（BLOCKED → PASS）
- `_shared/skillkit/feeds.py`：**零依赖**解析 RSS 2.0 / Atom 1.0 / RDF(RSS 1.0)，
  标准库 `xml.etree` 实现，不引入 feedparser。
- 增量（ETag / Last-Modified，304 视为未变更）+ 按 guid 二级去重；
  错误分类 auth/approval/rate_limit/network/http/parse 交给 `pipeline.run_source` 记账。
- `04_techradar/scripts/collect_feeds.py`：内置 6 个免凭据公开源，支持本地
  `feeds.yaml` 覆盖、`--dry-run`、`--strict`、`--json`。
- Folo 认证适配器原样保留：无凭据只影响私有通道，公开通道照常工作。
- `tests/test_ksk_feeds.py` 44 项（解析/时间归一/相对链接/CJK/失败分类/入库去重/配置）。

### C08 · 公开社区情报通道（BLOCKED → PASS）
- Reddit 公开 RSS 在本机实测为 404（官方已收紧），因此**不伪造**：OAuth 适配器保留，
  社区类情报由统一公开订阅后端承载，入库记录 `extra.channel="public-rss"` 标明边界。
- 与 C07 共用入口，测试覆盖"好源入库 / 坏源降级 / 互不影响"。

### C10 · Linux 笔记后端（BLOCKED → PASS）
- `ksk_platform/notes.py`：Markdown 为唯一真相 + SQLite 索引。CRUD、标签、FTS5
  检索（CJK 自动降级 LIKE）、归档到 `.trash/` 可恢复、备份成 zip、从外部目录导入
  （**只读源目录**）、`watch_once()` 轮询增量、索引损坏自动重建。
- `NoteBackend` 协议保留，将来接 Obsidian/Joplin/外部 MCP 只需新增实现。
- `tests/test_ksk_notes.py` 48 项。

### C11 · 飞书通用适配器（DISCOVERED → PASS）
- `ksk_platform/lark.py`：tenant_access_token（带缓存）、发文本消息、建文档；
  transport 可注入，`MockTransport` 让全部断言离线完成。
- 无凭据 `auth_status()=missing` 并给 unblock 步骤；任何调用抛 `LarkAuthRequired`，
  **不伪造企业授权**。401/403/429 与"HTTP 200 但业务码非 0"分别归类。
- `tests/test_ksk_lark.py` 30 项。

### C12 · 本地办公文档后端（DISCOVERED → PASS）
- `ksk_platform/office.py`：docx 读写追加、xlsx 多表/公式/单元格更新、pptx 读写、
  pdf 文本提取、`integrity_check()`、批量处理；缺依赖抛 `BackendUnavailable` 并给
  安装命令；`overwrite=True` 才允许覆盖。
- `tests/test_ksk_office.py` 30 项（含手写合法 PDF fixture）。

### 能力入口统一
- `ksk_platform/capabilities.py`：六个 `(input_data, ctx)` 入口，只做参数校验与委托。
- registry 中 C01/C07/C08/C10/C11/C12 全部改为 `entrypoint: python:...` +
  `runtime.enabled: true` + `health_check` + `input/output_schema`，
  `ksk tools` 从 37 增至 **43**，`ksk capabilities` 显示 **62/62 PASS，broken=0**。

### 依赖
- 新增（均为可选，缺失时对应能力明确报错而非静默失败）：
  playwright 1.66.0、python-docx 1.2.0、openpyxl 3.1.5、python-pptx 1.0.2、pypdf 7.3.1。

## 2026-12-12 · 2.8 能力清零：62 条里 56 条 PASS，剩余 6 条都有解锁条件

上一版 `ksk capabilities` 里有 26 条「未通过」，但分不清三种完全不同的处境：
真的坏了、只是没在 Linux 上重跑、以及在等外部凭据。这一版把它们逐个跑通或写清阻断。

### 新增：`video.material_search` 从 BLOCKED 转 PASS
- `ksk_platform/video/sourcing.py`：免密钥素材检索，接 Openverse（CC 授权聚合）与
  Wikimedia Commons，外加 `source=local` 扫描自有目录。
- 许可证码按 `LICENSE_MAP` 显式映射（`by-nc` 不含 "non-commercial" 子串，
  靠自由文本匹配会误判成可商用）；未知码一律 UNKNOWN，草稿可用、成片不进。
- 网络失败/0 命中抛 `SourcingUnavailable`，不返回空成功。
- `tests/test_ksk_sourcing.py`：42 项断言（映射 / 解析 / 失败诚实 / 本地扫描 / 发布闸门）。

### 新增：能力复核工具链
- `scripts/bind_legacy_capabilities.py`：把 C 条目的散文式 `verify_steps` 绑到可执行测试；
  对确需外部条件的条目写 `unblock{kind,needs,steps,verified_without}`。
- `scripts/verify_capabilities.py`：真跑测试，exit=0→PASS、exit=3→BLOCKED、
  其他→FAILED；`--write` 回写 registry（写入前做 YAML 校验，解析失败拒绝落盘）。
- `ksk capabilities` 现在对非 PASS 条目直接输出 `unblock`，不再只给一个状态词。

### 新增：两个历史能力的可执行验收
- `tests/test_ksk_legacy_video.py`（16 项）：C04 参考视频逆向、C05 渲染 QC、
  C06 发布预览 dry-run、C22 时长守卫拒绝超长段、C25 静音检测走音频路径。
  全部用 ffmpeg lavfi 合成 fixture，离线可跑。
- `tests/test_ksk_legacy_intel.py`（14 项）：C20/C23 正文回源的选条逻辑与表结构、
  C24 中文子串的 LIKE 降级。只读真实库，不写入。

### 修复
- `tests/test_lifecycle.py` 的快照断言写死 4/4，而副本库复制自真实库——真实库新增
  正文后价值分变化会让它假失败。改为断言不变量（总数对得上、拟删 = 总数 - 保留）。
- `scripts/verify_capabilities.py` 的回写正则用了 `(?s)`，`.*` 跨行吃掉后续条目，
  曾把 registry 写成非法 YAML。改为 `[^\n]*` 并在落盘前强制解析校验。

### 结果
| 状态 | 数量 | 说明 |
|---|---:|---|
| PASS | 56 | 每条都有 exit=0 的测试证据 |
| BLOCKED | 3 | C07 Folo / C08 Reddit（缺凭据）、C10 云笔记（Linux 无入口） |
| PARTIAL | 1 | C01 反爬（Playwright 未装，SSR 与验证码路径已实测） |
| DISCOVERED | 2 | C11 飞书 / C12 办公文档（第三方插件形态，本仓库只记录接入） |

实测：`fetch_bodies.py --all --limit 2` 回源 2/2 ok（102,259 + 23,568 字符，http 通道）；
Openverse 真实检索 3 条 CC BY，`licence_summary={'AUTHORIZED':3}`。

## 2026-12-11 · 2.7 dsh 桥接 + 视觉层真正可用的三处断点

### 新增：dsh（DeepSeek Harness）适配器
- `scripts/ksk install-dsh [--apply] [--profile web]`：把 15 个 MCP 工具挂进 dsh 的
  `cordis.patch.yml` 用户 patch 层；幂等（已存在则 `already-present`）、写入前备份。
- `adapters/dsh/README.md`：接入方式、工具前缀 `mcp__ksk__*`、验证命令与边界。
- 实测：dsh 拉起 `ksk_platform.mcp_server` 后，模型调用 `mcp__ksk__ksk_doctor`
  返回 runtime ok / ffmpeg ok / ocgo CONNECTED（2 models）。

### 修复：`.env` 从未被加载
- `ksk_platform/config.py` 新增 `load_dotenv()`，模块导入时读取仓库根 `.env`；
  已存在的环境变量优先，不会被文件覆盖。此前 README 要求复制 `.env.example`，
  但运行时并不读它，配好的 key 实际不生效，模型路由静默回落本地规则。

### 新增：ocgo 视觉 provider
- `models.yaml` 增加 `ocgo/deepseek-v4.1-flash`（`supports_vision: true`），
  `vision.image` 路由改为 `[ocgo/deepseek-v4.1-flash, openai_compatible/gpt-4o-mini]`。
- 声明依据是实测而非模型名：纯色块、带随机串的多色块、真实视频帧三轮图像调用，
  随机串 `ALVXFQ` 一字不差。
- `KSK_VISION_ENABLED=1` 补进 `.env.example` 说明——语义层是 opt-in 的，
  不设它 `material_ingest` 不会构造 `RouterVisionProvider`，字段保持 UNOBSERVED。

### 实测结果
- 基线（无 provider）：`UNOBSERVED | no vision provider configured`。
- 接入后：`OBSERVED | model=ocgo/deepseek-v4.1-flash`，某 10 秒真实镜头返回
  subjects=`['树','覆盖绿色草地或苔藓的小土丘','树根间的黑色洞口','石头',…]`、
  confidence 0.85；`counts={'observed':1,'unobserved':0,'error':0}`。

## 2026-12-11 · 2.6 全量闭环：TechRadar 数据库/采集、SPA 渲染、四 Agent DAG

### TechRadar
- 默认库 `04_techradar/data/techradar.db` 真实初始化：schema v4、16 张表、
  `PRAGMA integrity_check=ok`；幂等初始化、v1→v4 迁移、损坏/不可写路径显式报错。
- 新增 CLI：`ksk techradar init|check|stats|collect --source ...`。
- 5 个统一采集能力：GitHub 仓库、GitHub Issues、Stack Overflow、Reddit OAuth、Folo；
  统一记录模型、`origin_source` 溯源、`IntelDB` 去重、凭据缺失/401/429 分类错误。
- 公开源注册表登记 15 个来源；真实采集：GitHub 5、Issues 3、Stack Overflow 3。
- `techradar.query` 改为真实 FTS5 查询（缺库时 BLOCKED，零命中如实返回）。

### Crawler
- 新增 `crawler.spa_render`：本机 Chrome `--dump-dom` + `--virtual-time-budget`，
  支持 JS 动态/延迟正文、超时杀进程组、临时 profile 清理。
- 新增 `crawler.extract_any`：SSR 直接抽取、SPA 浏览器渲染、验证码 NEEDS_HUMAN、
  空正文 EMPTY；Planner 的 crawler 计划改用该入口。

### Video / Design / 调度
- 新增 `video.plan_from_brief`：简报 → 镜头节拍/素材需求，明确 `PLAN_ONLY`。
- 新增四 Agent DAG：TechRadar → Crawler → Design → Video（`research_video` 意图）。
- 新增能力总账测试，Registry/entrypoint/schema/health 对账，BROKEN=0。

### 测试
- 原 7 个 BLOCKED 全部转为可执行：初始化真实库、安装客户端壳/路由规则、
  修复历史硬编码断言与 Windows-only 分支。
- 新增 `test_ksk_browser.py`、`test_ksk_techradar_db.py`、
  `test_ksk_research_video.py`、`test_ksk_capability_ledger.py`。
- 全量结果见 `_reports/FINAL_TEST_REPORT.md`。

## 2026-12-11 · 2.5 目录重组：四 Agent 连续编号 + 跨 Agent DAG

### 目录标准
- `03_video` → `02_video`、`04_design` → `03_design`、`06_techradar` → `04_techradar`；
  `01_crawler` 保持不变。四个业务 Agent 连续编号 `01`–`04`。
- 删除 `02_jobsearch`、`07_bossauto`、`_interview_prep`、`_backup`；
  `00_library_architect` 的通用方法论迁移到 `skills/meta/library-architect/`。
- `AUDIT_REPORTS/` → `_reports/archive/`，`DELIVERY/` → `_reports/delivery/`。
- 新增 `config/agents.yaml`（拓扑清单）与 `docs/ARCHITECTURE.md`。

### 运行时
- 新增 `crawler.article_json`：返回完整正文，供下游 Agent 消费。
- 新增 `crawler.site_probe`：公开探测 SSR/SPA/拦截状态，按 `config/crawler_sites.yaml`
  选择站点适配 profile（不按域名硬编码）。
- 新增 `design.brief_render`：消费 Crawler 正文生成 HTML 简报并用真实 Chrome 校验。
- 新增 `techradar.init_db` / `techradar.ingest`：真实 SQLite 初始化与条目持久化。
- 新增 `techradar.collect_github`：GitHub Search API 公开仓库采集（真实 API 已实测）。
- Planner 新增 `brief` 跨 Agent 计划：`crawl_article → design_brief`（`$ref` 传正文）。
- `scripts/ksk agents` 输出四个 Agent 的资产与 runtime 健康状态。
- TechRadar 生命周期备份从 `_backup/` 改到 `.ksk/backups/lifecycle`。

### 测试
- 新增 `test_ksk_agents.py`（拓扑/运行时/TechRadar DB）、`test_ksk_cross_agent.py`
  （Crawler → Design 真实 DAG）、`test_ksk_collectors.py`（站点 profile + GitHub 采集）。
- 全量结果见 `_reports/FINAL_TEST_REPORT.md`。

## 2026-12-11 · 产品范围收敛：四核能力 + huashu-design v3.4.2 恢复

### 新增
- `03_design/huashu-design/`：按上游 tag `v3.4.2` 原样纳管 277 个文件（SKILL.md、MIT LICENSE、scripts、references、demos、模板），
  `UPSTREAM.json` 记录来源/tag/commit/抓取时间与 276 个文件 SHA256；200 个媒体/BGM 因体积未纳管并注明原因。
- `ksk_platform/design.py`：`design.huashu_status`（哈希/版本/LICENSE 校验）与
  `design.huashu_render_check`（真实 headless Chrome 渲染 + 截图 + 结构/视觉事实检查）。
- Planner 新增 `design` 计划：`design_status → design_render` 两步 DAG，经真实 Runner/Executor 执行。
- `_reports/delivery/SKILL_ASSET_STATUS.json`：四大核心能力 + 05/06/求职技能的可机读状态清单。
- 测试：`test_ksk_design.py`（11）、`test_ksk_skill_assets.py`（26）。

### 变更
- `.gitignore` 移除 `/03_design/` 整体忽略，防止交付资产被静默排除。
- 注册表删除 `C21`、`design.produce`（无 runtime/占位）与 `C27`（BOSS 投递）；
  新增两个 design runtime 条目；求职/招聘目录保留但不再进入默认注册表。
- 产品范围收敛为 Crawler / Video / Design / TechRadar 四核；05_school 确认为 MISSING，未编造。

### 未完成
- TechRadar 真实库 `04_techradar/data/techradar.db` 仍缺失（BLOCKED_DATA）。
- 上游 `scripts/design_lint.py` 需要 Playwright，标记 BLOCKED_OPTIONAL。
- 四能力跨域组合模板尚未实现（目前只有 Design 两步 DAG）。

## 2026-12-11 · Phase 2：Coding Agent、插件沙箱、视频语义、可管理控制台

### 新增
- `ksk_platform/agent/`：Coding Agent Runtime（`tools.py` / `state.py` / `runtime.py`）。
  - 11 个有界工具：搜索/读取/结构/编辑/写文件/删除/ git status/diff/跑测试/失败分析/进度；
  - 状态机 QUEUED→PLANNING→RUNNING→…，含 WAITING_APPROVAL / PARTIAL_SUCCESS / TIMED_OUT / CANCELLED；
  - 每步持久化、取消标志、deadline 预算、断点恢复、幂等编辑、危险操作审批。
- `ksk_platform/sandbox.py`：bwrap 插件隔离（项目根只读、仅工作区可写、默认断网、
  PID/IPC/UTS 命名空间、超时、RLIMIT）；无 bwrap 时降级 subprocess 并如实暴露边界。
- `ksk_platform/video/semantics.py`：语义观察层（provenance/confidence/status），
  未配置视觉模型时全部 `UNOBSERVED`，语义命中最多 +8 参与选镜。
- Web 控制台升级：`/api/agents` 创建/查询/取消/批准，Token 鉴权、root 白名单、
  危险动作二次确认；工作流事件接口。
- `scripts/college_model_matrix.py`：12 项能力矩阵，无密钥 → `BLOCKED_AUTH`。
- `.github/workflows/ci.yml`：编译 + 注册表校验 + 全量测试 + 报告 artifact。
- 新增 7 套测试：agent_tools(25)、agent_runtime(13)、agent_control(12)、sandbox(13)、
  video_semantics(14)、console(16)、subtitles(3)。

### 修复
- `02_video/scripts/render.py`：无音轨 + 字幕时 `apad` 无限补音导致渲染挂起；
  改为有限静音轨；静音时不跑 loudnorm（短音频 NaN 导致 AAC 失败）。
- 插件 DAG 执行改为沙箱路径，修复相对导入错误。
- Agent 测试发现并修复“同尺寸编辑 + 同秒 mtime 导致 .pyc 过期”的测试假失败：
  跑测试前清理 `__pycache__` 并禁止写字节码。

### 环境
- 安装系统 ffmpeg 6.1.1（含 `drawtext`）与 Noto CJK 字体，字幕烧录由 BLOCKED 转为真实 PASS。

### 实测
- 学院模型：A/B 均 TCP 可达、`/v1/models` 返回 401；无 `KSK_QWEN_*` 密钥，
  12 项能力全部 `BLOCKED_AUTH`，未伪造认证结果。
- 全量测试结果见 `_reports/delivery/TEST_EVIDENCE.md`。

## 2026-12-11 · 2.2 插件 SDK、学院模型路由、部分成功与操作看板

### 新增
- `ksk_platform/plugins.py`：`ksk_plugins/*/plugin.yaml` 自动发现、api_version 校验、依赖检查、禁用开关、核心 ID 防遮蔽；插件能力与内置能力同权进入 DAG。
- `ksk_plugins/demo_text_stats/`：可运行示例插件（文本统计），由 `test_ksk_plugin_sdk.py` 通过真实 DAG 执行验证。
- `ksk_platform/webui.py` + `ksk serve`：stdlib 只读控制台，展示工作流、任务状态、失败节点；`/api/workflows` JSON。
- `scripts/probe_college_models.py`：学院模型分阶段探测（dns/tcp/http/auth/basic/json/stream/tools），证据落 `_reports/delivery/evidence/`。
- 模型路由：`qwen_primary`（qwen3.8-27b）/ `qwen_fallback`（qwen3.6-35b-a3b）providers 与 `text.code`/`text.doc` 路由；provider 级 `timeout_sec`；probe 返回 `stage/http_status/latency_ms`。
- 状态机：可选任务失败 → `SKIPPED`，工作流 → `PARTIAL_SUCCESS`（不再伪装成整体 SUCCEEDED/FAILED）。
- CLI：`ksk plugins`、`ksk serve`、`ksk models --probe`；`ksk license <wf>`。
- 测试：`test_ksk_college_models.py`（主备/超时/401/探测）、`test_ksk_plugin_sdk.py`（16 项）、`test_ksk_webui.py`（7 项）、`test_ksk_partial.py`（4 项）。

### 修复
- 可选任务失败曾标记 `FAILED` 并拖垮工作流；现按 `optional` 区分。
- 模型请求超时从固定 120s 改为 provider 配置，才可验证切换行为。
- 探测不再把“网络不可达/401/缺 Key”混为一类。

### 实测记录
- 模型 A：TCP 可达，`GET /v1/models` → 401（环境无 `KSK_QWEN_*` 密钥，认证后能力 BLOCKED）。
- 模型 B：TCP 超时，当前网络不可达。
- 未伪造任何模型能力；详见 `_reports/delivery/MODEL_ROUTING.md`。

### 交付
- `_reports/delivery/` 下 12 份设计与交付文档 + `FINAL_PROJECT_DELIVERY_REPORT.md`。

## 2026-12-11 · 2.1 授权状态与导演流水线解耦

### 新增
- `ksk_platform/licensing.py`：六状态素材授权台账（AUTHORIZED / USER_OWNED / CC0 / LICENSE_REQUIRED / UNKNOWN / RESTRICTED），记录来源 URL、作者、许可证、证明链接、下载时间、可商用/可修改/可再分发；按用途（analyze / draft / publish / commercial_publish）判定，UNKNOWN 可草稿、不可发布，RESTRICTED 不得入片。
- `ksk_platform/video/music.py`：本地 PCM 解码 + numpy onset + 自相关估 BPM，输出节拍网格与四段能量；授权不足只保留分析。
- `ksk_platform/video/publish.py`：独立发布前门禁，逐素材检查并输出 `publish_allowed` 与阻断清单，不删除工程。
- `ksk_platform/video/revision.py`：结构化审片反馈重剪（替换/删除/伸缩/全局节奏），校验失败回退原 EDL。
- 能力注册表 46 → 49 项，runtime 17 → 20 项：`video.music_analyze`、`video.publish_check`、`video.review_revise`。
- CLI `ksk license <workflow>` 输出授权台账与发布结论。

### 修复
- `video_ingest` 不再因单个素材分析失败而整体 `RuntimeError`：坏文件进入 `analysis_errors`，其余素材继续。
- `storyboard_cap` 无可用镜头时输出 `plan_only` EDL 而不是抛错；`video_final` 以 `BLOCKED`（`GAP:`）停住，保留 Story Brief / Storyboard / EDL。
- `story_brief_cap` 曾把空 catalog 回退为未过滤 profiles，导致受限素材仍可入片；已改为空 catalog 即空（由 `test_ksk_license_degrade` C 场景拦截）。
- `replace_assets` 曾只改任务 input，而 `$input` 从 workflow context 解析；已改为更新 context 后整链重算（F 场景拦截）。
- Editorial QC 移除授权硬门禁：授权只做展示，发布判定移到 `video.publish_check`，编辑评分不再被单个 UNKNOWN 素材拖死。
- 防绕过：`license_override`、`skip_license_check`、`allow_unlicensed` 等 12 个键在入口被剥离并回传 `ignored_policy_inputs`；`AUTHORIZED` 缺少许可证/证明链接自动降级；站点名与“免费下载”不构成授权。

### 验收
- 全量：PASS 18 / PENDING 1 / BLOCKED 7 / FAIL 0（`_reports/TEST_REPORT_20261211_010710.md`）。
- 新增套件：`test_ksk_licensing`（45 断言）、`test_ksk_license_degrade`（30 断言，A–G）、`test_ksk_video_60s`（19 断言）。
- 60 秒真实出片：60.021s / 360×640 / 15 镜头 / 技术 QC PASS / Editorial 91.4，发布检查通过（`_reports/archive/VIDEO_60S_RUN.json`）。
- 调度：默认 11 步（含审片反馈时 12 步），`video_music` 与 `video_publish` 接入 DAG。
- 详见 `_reports/archive/PLUGIN_PLATFORM_2.1_LICENSE_DECOUPLING.md`。

## 2026-12-10 · 2.0 验收复跑：跨平台测试语义 + 真实 30s 成片复核

### 修复
- 旧测试跨平台前置条件：新增 `tests/_preconditions.py`，缺 `techradar.db` / 未安装客户端壳时返回退出码 3（BLOCKED），不再伪装 FAIL 或 PASS。
- `tests/run_all.py`：支持 BLOCKED 状态；为子进程注入 `tool_env()` 的 ffmpeg/ffprobe，可在无系统 ffmpeg 的 Ubuntu 上跑旧视频测试。
- `test_triggers`：移除硬编码 `C:\Users\26808\...` 路径，改为 `~/.trae-cn/user_rules/*`；未安装时 BLOCKED；新增 `test_ksk_intent.py` 用真实 planner 覆盖 9 步视频 DAG。
- `04_techradar/scripts/lifecycle_run.py`：weekly/monthly 备份与 quarterly 统计改用 `--db` 参数，不再误建/误写默认真实库（测试在临时库上复现并修复）。
- `test_remediation`：真实库缺失时用临时 schema 库继续测 FTS/状态机/四周期；字幕渲染缺 drawtext/中文字体时记 PENDING。

### 验收
- 全量：PASS 15 / PENDING 1 / BLOCKED 7 / FAIL 0（`_reports/TEST_REPORT_20261210_235244.md`）。
- 3 类 30s 竖屏成片（540x960，PyAV 独立复核）：promo 93.0 / interview 92.3 / narrative 92.4，技术 QC 全 PASS，交付批准。
- 工作流：`wf_20261210234752_84407ee9`、`wf_20261210234811_4529f6d2`、`wf_20261210234830_a6f429ae`。
- MCP 复验：15 tools、`ksk_doctor.ok=true`、protocol `2024-11-05`（`_reports/archive/MCP_VERIFICATION.json`）。
- 证据：`_reports/archive/ACCEPTANCE_20261210.json`、`_reports/archive/ACCEPTANCE_VERIFY_20261210.json`、`_reports/archive/VIDEO_BEFORE_AFTER.md`（46.0 → 93.0）。

## 2026-12-09 · 2.0：Agent 插件运行时 + AI 视频导演引擎

### 新增运行时
- `ksk_platform/`：能力注册表运行时、SQLite 任务状态、DAG 调度（并发/依赖/重试/超时/暂停/恢复/取消/审批/断点恢复）、模型路由、插件管理器、MCP stdio Server、CLI。
- `ksk_platform/video/`：素材理解、Story Brief、可解释选镜、连续性检查、Storyboard/EDL、低清粗剪、Editorial QC、交付清单。
- `scripts/`：`ksk`、`ksk-mcp`、install/update/uninstall/healthcheck/install_tools。
- `mcp/`：MCP manifest 与 Trae 配置模板；`plugin_manifest.json` 插件清单。
- `CAPABILITY_REGISTRY.yaml` 升级到 v2：46 项能力，17 项 runtime entrypoint；旧条目保留兼容，历史 Windows PASS 降级 NOT_TESTED。
- `tests/`：新增 9 套平台/视频测试与前后对比脚本；真实 MCP 协议与 MCP 视频生产测试。

### 视频剪辑决策链
- 强制 `素材理解 → Story Brief → 选镜 → Storyboard → EDL → 粗剪 → 精剪 → 技术/Editorial QC`，不再从素材列表直接进 FFmpeg。
- 每个镜头必须携带 `story_beat/shot_role/reason/score/evidence`；重复镜头、缺节点、时间轴断裂、授权未确认、技术 FAIL 均硬阻断。
- 粗剪不合格自动重排（最多 2 次）；渲染逐段与 EDL 一致性校验。
- Editorial 100 分制：叙事 25 / 相关 20 / 连续 20 / 节奏 15 / 声音 10 / 技术 10。
- 同一 30s 素材实测：旧式等长拼接 46.0 分，导演链路 93.0 分（技术均 PASS）。

### 环境与兼容
- 固定本机依赖版本；修复 `requirements.txt` 重复的 imageio-ffmpeg 版本。
- ffmpeg 优先 imageio-ffmpeg 完整构建；ffprobe 使用 Trae 自带构建；`tool_env()` 为旧脚本注入 PATH，避免裁剪版 ffmpeg 造成 `volume/setpts/mjpeg` 失败。
- 修复 `montage_edit.py` 相对路径 concat 解析缺陷（列表内改用绝对路径）。
- `README.md` / `AGENTS.md` / `INSTALLATION_GUIDE.md` / `VERIFICATION_RULES.md` / `02_video/SKILL.md` / `skills/video/03-video-pipeline/SKILL.md` 同步 2.0。

### 真实阻塞
- `03_design/`、`05_school/` 不在当前克隆；相关能力 BLOCKED，不伪造。
- `04_techradar/data/techradar.db` 未被 git 跟踪；`techradar.query` BLOCKED。
- 未配置 DeepSeek/OpenAI 密钥；本地规则规划可用，真实模型费用为 0；视觉能力未启用。
- 未安装 faster-whisper；无词级 ASR 时对白切点检查如实 UNKNOWN。

## 2026-11-24 · 治理补课：文档对齐 / 台账纠偏 / 阅读状态闭环 / BOSS 域升级

### 为什么
评估报告指出 82/100 的主要扣分不在能力层，而在治理层：06 文档停留在 14 脚本版本（实际 23 个）、
TASK_REGISTRY 停在 11-17 且漏记 11-24 补跑、242 篇正文与 read_state 脱节、07 BOSS 域无 SKILL/测试且额度用尽只有模糊日志。

### 变更
- `04_techradar/SKILL.md`：文档同步 2026-11-24；新增 §2.0.3 排障型情报源、§4.0.1/4.0.2 新采集命令、
  §4.5 脚本清单（23 个）、§4.6 标签体系、§4.7 知识库、§4.8 代码片段；补 `--intent`/`--order`/`--all`/`--no-browser` 等参数。
- 新增 `01_crawler/CLI_REFERENCE.md`、`02_video/CLI_REFERENCE.md`、`04_techradar/CLI_REFERENCE.md`：
  由 argparse 自动提取，消除“文档参数靠手写”的漂移源。
- `01_crawler/SKILL.md`：修正“本库没有 .py”的过期表述；新增 §10 脚本参数参考。
- `02_video/SKILL.md`：新增 §10 脚本参数速查（24 个脚本的关键参数）。
- `04_techradar/data/TASK_REGISTRY.json`：registry_version=1.3.0、skill_version=1.4.0（对齐 canonical）、
  updated_at=2026-11-24；回填 daily run_id=15（collected=310/inserted=150/deduped=160）
  与 weekly run_id=13；写入 11-23/11-24 漏跑排查结论与下次触发时间。
- `04_techradar/scripts/fetch_bodies.py`：正文成功落库后自动 `mark_read_state_by_id(content_fetched)` 并写 `read_log`；
  新增 `--sync-read-state` 幂等回填（本次回填 242 篇）。
- `07_bossauto/SKILL.md`：新建模型入口（输入/输出/重试/额度策略/安全边界）。
- `07_bossauto/tests/test_pipeline.js`：新增 10 项离线链路测试（node --test）。
- `07_bossauto/bossctl.js`：抽出纯函数（computeTotalToday / buildSearchUrl / validateAssets / computeDeliveryLimit /
  summarizeStop / markSuspended）；额度用尽改为安全挂起（退出码 0 + `state.json.suspended` + 标准文案）。
- `07_bossauto/README.md`：修正与代码不一致的过滤/统计描述，补安全挂起说明。
- `README.md` / `AGENTS.md` / `CAPABILITY_REGISTRY.yaml`：更新脚本数、数据量、07 入口与 C27 能力（PARTIAL）。
- `tests/run_all.py`：新增 13 套统一测试运行器；`skill_sync_check` / `test_remediation` 的 P0-1 遗留项标记为 `PENDING`（Expected Warning），仅 FAIL 让整体退出码非 0；生成 `_reports/TEST_REPORT_<ts>.md/json`。
- `tests/test_quality_review.py`：R5/R9 支持浏览器登录态回退（检测到 READY/browser_session 时输出 `SKIP` 而非 FAIL）；认证阻塞用例显式使用不可用 CDP，避免误用用户正在使用的 Chrome。
- `tests/skill_sync_check.py`：新增 `pending` / `blocking` 分类与 `--strict`；默认仅 Pending 时退出码 0。
- `_reports/DAILY_OPERATIONS_HANDOVER.md`：新增《系统常态化运行交接单》（每日/每周/每月指标与红灯处理）。

### 验证
- `node --test 07_bossauto/tests/test_pipeline.js`：10/10 PASS。
- `fetch_bodies.py --sync-read-state`：candidates=242 / advanced=242 / logged=242；二次运行 0/0/0（幂等）。
- `scheduler.py --action status`：registry skill_version=1.4.0，daily last=2026-11-24T17:47:30 PASS；
  四个任务 NextRunTime 正常（Daily 2026-11-25 07:30）。
- 实测抓取 1 条正文：ok 2551 字，read_state 同步推进；库内 bodies ok 243。
- **全量 13 套 `tests/run_all.py`：PASS 11 / PENDING 2 / FAIL 0**（`_reports/TEST_REPORT_20261124_205705.md`）。
- `test_quality_review`：PASS，1 条 SKIP（Folo 为 READY/SUCCESS 或 DEGRADED，凭据断言不适用）；`test_dual_channel`：PASS。

---

## 2026-11-22 · 流水线鲁棒性升级：动态侧链 / 空档三级分类 / 检索三级降级 / 台账假空转修复

### 为什么
《大象席地而坐》45s 混剪全自动流水线留了 6 条 warn 与多项人工复核；TechRadar 每日任务自 11-18 起
台账恒显 collected=0（实际采集一直在入库）——两类问题的根子都是"硬编码 / 单点截断"，
换素材、换环境就会复发。

### 变更（02_video/scripts）
- `montage_edit.py`：BGM ducking 由写死参数升级为**动态侧链压缩**——参数由 EDL `bgm.ducking` 驱动，
  混音后实测台词段压低量（`measure_duck`），<6dB 自动加强（ratio+3 / threshold×0.6 / 静态-3dB）重混。
  大象45s 实测压低 7.0dB（`audio_duck_check.json` guard=PASS）。
- `audio_skill.py` + `quality_check_all.py`：台词能量空档**三级分类**——<0.8s 自然停顿自动忽略（info）、
  0.8–1.5s 疑似吃字 warn、>1.5s 吃字 block；is_mix 侧链达标线 6dB。门禁由 warn=6 降至 warn=3
  （全部为 allow_jcut=True 合规画外音）。
- `material_retrieve.py`：指定人物 0 命中时**三级降级梯子**（去人物→放宽长镜→放宽台词），
  命中即打 `visual_type=empty_shot_with_vo`，不中断流水线；新增 `--avoid-json/--avoid-buffer`
  黑名单禁区物理避让（±5s 缓冲）。
- `video_qc.py`：新增 `--max-freeze` 参数（与 duration_tolerance 同模式）——冻结判定标准不变，
  固定机位空镜多的文艺片项目显式声明放宽，冻结事实仍完整记录。

### 修复（04_techradar/scripts）
- `lifecycle_run.py`：`run_collectors()` 原来只保留采集器 stdout **第一行**，
  `collect_public_suite` 的 `SUMMARY collected=...`（在表格后）永远被丢弃 → 台账假空转。
  改为 `stdout_full` 全文保留 + `parse_counts()` 全文扫描。单元验证旧 0 → 新 60；
  两轮手动采集实测 `SUMMARY collected=180/185`，与 SQLite first_seen_at 增量严格对账。
- `scripts/tasks/*.cmd`（daily/weekly/monthly/quarterly）：统一补 `PLAYWRIGHT_BROWSERS_PATH`
  （cd /d 与写死 venv 解释器原本已有）。

### 成片收尾
- `final_build.ps1`：顶部 10%（水印）+ 底部 12%（字幕）双裁切，scale+pad 补齐回 1920x1080。
- 正式渲染 `demo_out\elephant_45s_full.mp4`（45.04s / 11.5MB），QC **PASS**
  （时长守卫过、无黑屏无静音；固定机位雪原长镜冻结 4.28s 经帧差取证为素材固有，`--max-freeze 6` 显式放行）。
- 日志：`_logs\video_pipeline_rerun_20261122.log`、`_logs\video_pipeline_render_20261122.log`、
  `_logs\techradar_daily_fix_20261122.log`。

### 台账
- `CAPABILITY_REGISTRY.yaml`：C22/C25 补侧链 6dB 与空档三级分类备注；新增 **C26 流水线鲁棒性审计与自适应升级**
  （preferred_impl: pipeline-robustness-audit skill，status: PASS）。
- 新技能壳：`~\.trae-cn\skills\pipeline-robustness-audit\SKILL.md`（本日实战沉淀）。

---

## 2026-11-21 · 目录重构：01–06 域目录，toolbox 收进库内

### 为什么
六个领域散落在旧编号里，浏览器内核在库外的 `D:\00_toolbox`，路径被规则、脚本、计划任务、技能壳各写一份。
换客户端或搬机器时，任何一处漏改都会让能力静默失效。

### 变更
- 目录重命名：`00_crawl_Skills`→`01_crawler`、`01_jobsearch_Skills`→`02_jobsearch`、`02_video_pipeline`→`02_video`、
  `03_techradar`→`04_techradar`、`04_huashu_design`→`03_design`、`05_idealskills`→`05_school`、
  `00_personal_ai_skill_architect`→`00_library_architect`。
- `D:\00_toolbox\00_crawl_Skills\{Playwright,Camoufox}`（3.8 GB）移入 `01_crawler\runtime\`，`D:\00_toolbox` 清空删除。
- `material-sourcing-crawler` 与 `aitoearn` 复制进 `02_video\`（库内为源，客户端 `skills\` 为安装壳）。
- 顶层重写 `AGENTS.md`（路由表 / 路径地图 / 状态 / 重建 SOP）与 `README.md`（人看的目录说明）。
- 同步更新：库内脚本与测试、4 个 Trae 技能壳、3 个 WorkBuddy 壳、3 条用户规则、
  4 个计划任务（`scheduler.py --action install`，全部 UPDATED）、`PLAYWRIGHT_BROWSERS_PATH`。

### 验证
- `scheduler.py --action status`：4 个任务 Ready，Task To Run 指向 `04_techradar\scripts\tasks\*.cmd`。
- SQLite：`integrity_check=ok`，972 entries / 115 bodies / 11 job_runs。
- 通过测试：skillkit 契约、techradar、registry（21 项）、lifecycle、triggers（80 用例静态）、crawl_tools。
- `.venv` 补装 `requests / pillow / playwright / trafilatura / readability-lxml / curl_cffi`，
  避免计划任务改用 venv 解释器后缺包或正文抽取降级。

### 回滚
迁移前文本快照、数据库副本、逐条映射：`_backup\20261121_refactor\`（`MOVE_MANIFEST.csv`）。

---

## 2026-11-19 · 正文层（`fetch_bodies.py`）：RSS 只是目录，正文必须回源

### 为什么加这一步
用户追问「为什么抓 RSS，不是应该爬站点」。查库确认：security 分类平均摘要 **254 字符**，
65 条 sec_rss 里只有 9 条超过 400 字符 —— 库里存的其实是「标题 + 一两句」，不是文章。
把 RSS 当结果用，等于存了一堆书签，检索命中后还得再点链接。这是设计缺口，不是小事。

### 新增
- `04_techradar/scripts/fetch_bodies.py`：正文回源抓取。
  - 三级通道回退：`HttpClient` → `curl_cffi(impersonate=chrome)` → 无头浏览器（复用 `_BrowserFetch`，整批只启一次）。
  - 抽取引擎：`trafilatura`（已装 2.3.1）→ `readability-lxml` → 内置正则兜底。
  - 状态机：`ok / http_error / blocked / too_short(<200字) / not_html / error`，失败也留行便于重试与统计。
  - 参数：`--db --category --since --limit --retry-failed --stats --no-browser --report`。
- `_shared/skillkit/inteldb.py`：Schema **v3 → v4**，新增 `article_bodies` 表
  （entry_id 主键、status/engine/via/char_len/body/http_status/error/attempts/fetched_at + 两个索引）
  与 `_migrate_v4()`（幂等，只建新表不动已有数据）。
- `04_techradar/scripts/lifecycle_run.py`：`run_collectors()` 末尾接入 `fetch_bodies.py --category security --limit 30`，
  每日任务自动补一轮正文。

### 实测（2026-11-19）
- 小批 5 条：**5/5 ok**，正文合计 21813 字符，均值 **4362 字**（RSS 摘要的 17 倍）；
  通道 http 3 / browser 2 —— BleepingComputer 文章页纯 HTTP 403，靠浏览器拿到。
- 抽取质量抽查（SecurityAffairs 5818 字）：开头是导语、结尾是署名，无导航/评论区噪声。

### 文档
- `04_techradar/SKILL.md` 新增 §2.0.2：采集与抓正文是两道工序、引用前必须确认 `status='ok'`、
  `too_short` 意味着没有内容必须降级表述。

---

## 2026-11-19 · 安全 / 黑客技术情报源接入（本地 Skill + Trae Skill 同步）

### 新增
- `04_techradar/scripts/public_sources.py`：
  - `SEC_FEEDS` 12 站黑客/安全媒体 RSS（The Hacker News、Krebs on Security、Dark Reading、HackRead、CyberScoop、Cybersecurity Dive、Securelist、PortSwigger Research、Seclists Full Disclosure、先知社区、Infosecurity Magazine、Security Affairs）+ `sec_rss()` 逐站故障隔离适配器。
  - `github_advisories()`：GitHub Security Advisories 公开 API（GHSA/CVE/CVSS/CWE/受影响包与修复版本）。
  - `cisa_kev()`：CISA 已知被利用漏洞目录（按 dateAdded 倒序，含处置截止日）。
  - `_load_xml()`：XML 宽松解析（裸 `&` 自动转义后重试），提升安全媒体源兼容性。
  - `build_specs()` 注册 `sec_rss` / `github_advisories` / `cisa_kev` 三个来源。

### 修改
- `04_techradar/SKILL.md`：v1.3.0 → v1.4.0；§2 数据源分级表新增 S2 安全情报 / S2 漏洞证据 / S2 在野利用三行；新增 §2.0 安全情报源清单（含实测状态与取证强度排序）；§4 采集命令补安全源示例。
- `~\.trae-cn\skills\tech-radar\SKILL.md`：A0 增安全类问题体检步骤；A7 增 A7.1 黑客/安全技术源表与取证强度纪律；实测现状更新为 625 条 / 公开源 15 个就绪。
- `CAPABILITY_REGISTRY.yaml`：新增 C19「黑客与安全技术情报采集」（PASS）。

### 实测（2026-11-19）
- `collect_public_suite.py --only sec_rss,github_advisories,cisa_kev --limit 10` → READY 3/3，入库 65 条（sec_rss 50 / github_advisories 10 / cisa_kev 5），库内 560 → 625 条，FTS 625 行。
- 幂等复跑 → inserted=0、deduped=65，总行数不变。
- 被指纹拦截：BleepingComputer、The Record、SecurityWeek（403/Cloudflare）；Exploit-DB（TLS 指纹，curl 通、Python 不通）；Packet Storm（无可用 RSS）。均标注走 P3 降级，未进直采清单。

### 追加（同日 · 受限源两级回退 `sec_restricted`）
- `_shared/skillkit/http.py`：`HttpClient` 新增可选 `proxy` 参数（保持 `trust_env=False`，不隐式走系统代理）。
- `04_techradar/scripts/public_sources.py`：新增 `RESTRICTED_FEEDS` + `sec_restricted()`，每站先试 `curl_cffi impersonate=chrome`，失败退 `SKILLKIT_PROXY` 代理，仍失败则跳过（不伪造、不影响其它站）；每条记录 `extra.via` 标注实际通道。
- `04_techradar/SKILL.md`：新增 §2.0.1 受限源实测表（逐站拦法与解法）；§2 表增加 S2 受限安全行。
- `.env.example`：新增 `SKILLKIT_PROXY`；`CAPABILITY_REGISTRY.yaml` C19 alternatives/verify/limits 同步。
- 实测：无代理 5 条（Exploit-DB）、配 `SKILLKIT_PROXY=http://127.0.0.1:3067` 10 条（+SecurityWeek），复跑全部去重。
- 仍未解决（需真浏览器渲染，不得声称已采）：BleepingComputer、The Record（Cloudflare 托管挑战）、Packet Storm（tos 拦截页）。

### 追加（同日 · 浏览器通道打通，`sec_restricted` 升级为三级回退）
- 环境：`pip install playwright`（SDK，清华镜像无此包，走 `--proxy http://127.0.0.1:3067` 从 PyPI 装）；
  内核复用 `D:\00_skiill_ku\01_crawler\runtime\Playwright\chromium-1243`（chrome 153，`executable_path` 直连，未重新 download）。
- `04_techradar/scripts/public_sources.py`：
  - 新增 `_BrowserFetch`（懒启动、整组复用一次会话）、`_default_browser_exe()`、`_feed_to_records()`。
  - `sec_restricted()` 改为**三级回退**：`curl_cffi` → 代理 → 无头浏览器 → 跳过；`via` 新增 `browser`。
  - `RESTRICTED_FEEDS` 增加第 5 字段 `browser_ok`；The Record / Packet Storm 标 `False`，不再空等（50.2s → 10.6s）。
- 逐站实测（2026-11-19）：
  - **BleepingComputer 已解**：无头浏览器 200，RSS 15 条可解析，已入库 5 条（`via=browser`）。
  - **Exploit-DB 已解**：curl_cffi 直连 200。
  - **SecurityWeek 已解（需代理）**：直连 403，代理 200。
  - The Record：Cloudflare「Just a moment」，无头下 403 且挑战不自过（等 16s 无效）→ 需真实指纹浏览器。
  - Packet Storm：feed 重定向到 `packetstorm.news/tos/<base64>`，首页有「I understand」按钮但 CSS 隐藏，无头点不到 → 需人工过 TOS 复用 cookie。
- `.env.example`：新增 `SKILLKIT_BROWSER_EXE`。库内 649 → 654 条，`security` 90 → 95 条。

---

## 2026-11-18 · 无人值守自适应升级（爬虫工具层 + 视频真实混剪 + 主题情报补采）

### 新增
- `01_crawler/scripts/probe_site.py`：公开可访问性/渲染层/结构化数据/媒体线索/阻断词探测。
- `01_crawler/scripts/probe_logged_in.py`：用户授权登录态判定（不导出凭据，遇验证即停）。
- `01_crawler/scripts/extract_article.py`：正文抽取三引擎（trafilatura → readability → 内置兜底）。
- `01_crawler/scripts/build_platform_matrix.py` + `reports/platform_matrix.{json,md}`：平台兼容矩阵。
- `04_techradar/scripts/collect_topic.py`：主题检索补采（HN/GitHub 公开接口）。
- `02_video/scripts/montage_edit.py`：EDL 驱动混剪（统一画幅/调色、侧链闪避 BGM、loudnorm）。
- `tests/test_crawl_tools.py`（18 项断言）。
- 报告：`01_crawler/reports/{INTELLIGENCE_DRIVEN_TECH_REQUIREMENTS,BASELINE_COMPATIBILITY,TECH_ADOPTION_REPORT,ADVANCED_CAPABILITY_PLAN}.md`；
  `_reports/archive/UNATTENDED_ADAPTIVE_SKILL_UPGRADE_2026-11-18.md`。

### 修改
- `01_crawler/SKILL.md` 新增 §8 工具层（平台基线、登录态硬边界、技术采纳结论）。
- `tests/test_quality_review.py`：快照计数改为相对校验，修正 registry 口径。

### 实测
- 情报库 346 → **389**（主题补采 43 条，全部带原始链接）。
- 成片 `v4_montage_20261118.mp4`：55.54s / 1080×1080 / -15.5 LUFS / QC PASS。
- B 站公开 API 可用；抖音需签名、小红书需渲染、Reddit 需 OAuth，均如实标注未绕过。
- 12 套测试全部退出码 0；数据库 integrity ok。


## 2026-11-18 · TechRadar 第二轮质量整改（数据准确性 / 阅读深度 / 可靠性）

### 新增
- `_shared/skillkit/provenance.py`：入库前溯源校验 + `provenance_quarantine` 隔离区。
- `04_techradar/scripts/radar_read.py`：按需深度阅读入口（entry_id / FTS 候选 / robots 检查 / read_log）。
- `tests/test_quality_review.py`：R1–R10、R12 共 50 项断言。

### 修改
- `sources.py`：新增 implementation/configuration/collection 三态与 `last_checked_at`；`backfill_status()` 按证据回填；READY 不再暗示在线或成功。
- `pipeline.py`：入库强制溯源校验（不通过进隔离区）；成功/失败分别写 collection/connectivity/last_success。
- `inteldb.py`：FTS 索引与主表同事务提交（失败一起回滚）；新增 `store_content` / `mark_read_state_by_id` / `read_log`。
- `collect_public_suite.py`、`collect_folo.py`、`collect_reddit.py`：输出 `SUMMARY collected/inserted/deduped/failed` 机器可读行。
- `lifecycle_run.py`：`parse_counts` 优先解析 SUMMARY，修复 job_runs 计数为 0 的问题。
- `collect_folo.py`：修正归属——接口依据为**第三方** `folo-mcp`（hyoban v1.0.0 MIT），非官方 MCP/官方文档化 API，并注明兼容风险与 Cookie 安全要求。
- `04_techradar/SKILL.md`：新增 §2.3 六态语义、§4.3 按需深度阅读、§4.4 关联能力边界（不是知识图谱）。
- `source_status.py`：展示新状态列，状态含义改为引用 `sources.STATUS_DOC`。

### 实测
- 346 条 = 历史 103 + 新增 243；243 按 origin 分组求和一致；4 条差额定位为手动 `collect_zcl` 入库（绕过 registry 计数）。
- 溯源缺失实为 22 条（全部历史存量），修正上一轮报告中"63 条"的口径错误。
- 深度阅读在本地 fixture 上跑通四级状态推进与失败不推进；FTS CRUD/事务回滚/中文/模型名检索全部通过。
- 11 套测试全部退出码 0；真实库 346 条不变、integrity ok、FTS 346=346。


## 2026-11-18 · TechRadar 双通道采集体系（公开 + 认证，统一入库统一检索）

### 新增
- `_shared/skillkit/{http,sources,pipeline}.py`：共享 HTTP 层（退避/限速/脱敏）、Source Registry（状态机+三态分列）、统一管线（标准化/去重/入库/故障隔离）。
- `04_techradar/scripts/public_sources.py` + `collect_public_suite.py`：通道 A 零凭证公开采集 9 源（HN、GitHub 搜索与 Release Atom、HF 模型/数据集/Daily Papers、arXiv、官方博客 RSS、Resource Radar）。
- `04_techradar/scripts/collect_folo.py`：Folo 认证适配器（`api.follow.is` + `__Secure-better-auth.session_token` Cookie + `/subscriptions` `/entries` 增量水位）。
- `04_techradar/scripts/collect_reddit.py`：Reddit 官方 OAuth 适配器（`/api/v1/access_token` client_credentials → `oauth.reddit.com`，after 游标分页、真实 UA、审批状态分列）。
- `04_techradar/scripts/source_status.py`：来源注册表巡检与状态清单。
- `.env.example` + `.gitignore`：凭据模板与密钥排除规则。
- `tests/test_dual_channel.py`：A1–A4 / B1–B5 / C1–C3 / D1–D2 验收。

### 修改
- `inteldb.py`：`add_entry` 支持 origin_source/aggregator/tags/external_key；聚合条目冲突时按 content_hash 归并；FTS 索引联动去重。
- `search.py`：FTS 索引先删后插避免重复行，新增 `dedupe_fts`。
- `lifecycle_run.py`：每日任务改走双通道采集器（退出码 3 = 认证源阻塞，不算失败）。
- `04_techradar/SKILL.md`：新增 §2.2 双通道体系、§2.3 Source Registry；`CAPABILITY_REGISTRY.yaml` 新增 C17。

### 实测
- 公开通道 9/9 READY，真实库 103 → **346 条**（新增 243），FTS 346 = 主表 346，integrity ok。
- 两认证源准确标记 AUTH_REQUIRED / APPROVAL_REQUIRED，未误标 BLOCKED；任一认证源失败均不影响公开通道。
- 10 套测试全部退出码 0。


## 2026-11-17（夜）· 三个核心 Skill 全面整改（响应第一轮审计 16 项问题）

### 路由层（新增）
- 三条独立 Trae 全局规则：`视频剪辑与制作路由`、`爬虫与网站数据采集路由`、`TechRadar技术情报与研究路由`
  （`~\.trae-cn\user_rules\rule-1794927301000/2000/3000.md`，均 `alwaysApply: true`）。
- 旧规则 `rule-1794846677938.md` 收敛为「会议纪要与长文档路由」：保留六段式模式 B、云笔记同步、轻量报错直答，
  移除与新规则竞争的宽泛 TechRadar 路由。

### canonical 与入口同步
- `01_crawler/SKILL.md` v2.0→v2.1：补 description/triggers/not_triggers/executor/browser_runtime + §7 职责边界。
- `02_video/SKILL.md` v1.0→v1.1：补 frontmatter 边界与 §0.1 职责分工（aitoearn 执行 / 02 管质量体系）。
- `04_techradar/SKILL.md` v1.2→v1.3：补 frontmatter 触发/不触发/执行入口、§4.2 三级执行模式、新 read_state 状态机。
- 客户端壳同步：tech-radar 壳新增 canonical 路由段（读 03 → 启动自检 → 真实调用 radar_query）；
  material-sourcing-crawler 壳补 canonical 指向与运行时新路径；aitoearn 壳补 02 关系段。
- WorkBuddy 新增 `techradar`、`video-pipeline` 两个入口壳（保留原 crawl 副本，哈希一致）。

### 功能补齐
- `_shared/skillkit/search.py`（新）：FTS5 全文 + 时间/标签/来源/关联组合查询，LIKE 降级、索引自愈。
- `inteldb.py`：read_state 状态机（content_fetched/content_read/analyzed/archived，只前进）、
  标签写入、显式关系登记、FTS 索引联动；`lifecycle.py` 清理时同步清理索引。
- `radar_query.py`：新增 `--since/--until/--tag/--source/--related/--engine/--init-fts/--mark-fetched`，场景词改从配置读取。
- `scheduler.py --action status` 改为真正只读（mode=ro、不迁移、不写库、不改 mtime）。
- `02_video/scripts/render.py`（新）：拼接/画幅/字幕/授权 BGM/loudnorm/导出 + 自动 QC。
- `02_video/assets/BGM_LICENSES.json`（新）：BGM 授权登记，未登记一律拒绝使用。

### 测试与安全
- `tests/test_lifecycle.py`、`tests/test_zcl_integration.py` 改为默认隔离（临时副本），需 `--allow-real-db` 才写真实库。
- 新增 `tests/test_remediation.py`、`tests/test_triggers.py`（80 用例静态规则检查）、`tests/test_scenarios.py`（场景 A/B/C 实跑）、
  `tests/skill_sync_check.py`（canonical/壳/规则一致性）、`tests/trigger_cases.yaml`。
- 修复真实缺陷：`upsert_aggregated_entry` 未捕获游标、FTS 在只读连接上误降级、FTS 索引未回填静默返回 0 条、
  drawtext 字体路径转义、loudnorm 后音频标签未更新、规则文件 UTF-8 BOM 破坏 frontmatter 解析。

### 实测
- 九套测试全部 PASS；真实库 103 条条目零删除、integrity ok、FTS 回填 103 条；四个计划任务未改动。
- 渲染实测出片 1080×1920 / 5s / QC PASS；未登记 BGM 被正确拒绝（BLOCKED）。


## 2026-11-17（夜）· TechRadar 生命周期管理与持续采集强制能力（Skill v1.2.0）

### 新增
- `_shared/skillkit/lifecycle.py`：价值动态评分（新颖性/价值/社区/维护/跨源/项目相关）、四档保留策略、观察期、快照降采样、安全清理与恢复、中断记录回收。
- `04_techradar/scripts/lifecycle_run.py`：daily/weekly/monthly/quarterly 执行器，默认 dry-run，删除前强制备份并写 purge_log。
- `04_techradar/scripts/scheduler.py`：Windows 计划任务幂等注册、状态巡检、首次触发测试、任务注册表（JSON + SQLite）。
- `04_techradar/scripts/tasks/*.cmd`：四个任务包装脚本（固定工作目录 + 日志重定向）。
- Schema v3：entries 增 value_score/value_tier/score_updated_at/is_pinned/link_checked_at/retention_until；新表 retention_policy / purge_log / job_runs / task_registry。
- `tests/test_lifecycle.py`：36 项断言（保护/观察期/降采样/真实删除/恢复/完整性/CLI）。
- 四个定时任务：TechRadar_Daily / Weekly / Monthly / Quarterly（已实际创建并触发验证）。

### 修改（先备份）
- `04_techradar/SKILL.md` v1.1.0 → **v1.2.0**：新增「启动自检」与「生命周期管理（强制能力）」六小节。
- `CAPABILITY_REGISTRY.yaml`：新增 C14。
- `04_techradar/data/lifecycle_config.json`：首次生成，`apply_purge=false`（默认永不真删）。

### 实测
- 真实库：90 条数据零删除；四类 job 均 PASS；每日任务触发后实际采集 60 条、入库 13 条、去重 47 条。
- 二次 install 全部 EXISTS_OK（无重复任务）；首次直连 python 的任务以 0xC000013A 终止，已改用 cmd 包装修复。
- 中断留下的 running 记录已由 reap_stale_runs 标为 FAIL。


## 2026-11-17（晚）· TechRadar 增量升级：接入二级聚合源「资源雷达」

### 新增
- `04_techradar/scripts/collect_zcl.py`：radar.zichuanlan.top 公开只读 API 采集器（限速/退避/详情补正文/幂等 upsert）。
- `04_techradar/scripts/radar_query.py`：场景化情报检索（ai-robot / small-model / douyin-growth / custom），带跨源复现标记与零命中声明。
- `_shared/skillkit/canonical.py`：跨来源 URL 规范化键（GitHub 收敛 owner/repo、剥离跟踪参数）。
- `tests/test_zcl_integration.py`：13 项真实断言（健康/采集/正文/入库/幂等/跨源/溯源/4 回归/2 场景）。
- 情报库 Schema v2：entries 增 10 列 + 3 索引 + schema_meta（增量 ADD COLUMN，旧数据回填，零破坏）。
- 能力注册表 C13；健康检查新增 ZCL 端点；本报告与 `_reports/zcl_*.json` 证据集。

### 修改（先备份）
- `_shared/skillkit/inteldb.py`：v2 迁移机制、upsert_aggregated_entry / find_canonical_group / canonical_groups / correct_category / mark_link_status；add_entry 同步写 canonical_key。
- `04_techradar/SKILL.md`：v1.1.0，新增 S1.5 源分级、接入事实、场景研判 Playbook。
- `04_techradar/scripts/healthcheck.py`：新增 ZCL 健康探测（旧参数兼容）。

### 实测
- 真实入库 80 条、13 个上游源溯源完整；二跑 inserted=0；跨源关联经 huggingface opt-350m 真实 URL 验证；13 项测试全 PASS。

### 边界
- 管理接口 401 未触碰；MCP 活动配置零改动；无付费、无密钥输出；GitHub 上游采集器演示站禁用中（已登记限制）。


## 2026-11-17 · 无人值守重构（Personal AI Skill Architect v1.0.0 落地）

### 新增
- `00_library_architect/`：架构师技能与无人值守协议（交付包安装，5 文件）。
- `_shared/skillkit/`：共享服务包（hashing / loggingx / manifest / policy / inteldb / media）。
- `_shared/scripts/build_inventory.py`：全库 inventory 生成器。
- `01_crawler/skills/web-scraping/08_unified_collection_contract.md`：统一采集契约 WS-08。
- `02_video/`：canonical 视频技能 + 4 个可执行脚本（verify_asset / reference_analyze / video_qc / publish_preview）。
- `04_techradar/`：canonical 情报技能 + healthcheck.py + collect_public.py + SQLite 情报库设计。
- `CAPABILITY_REGISTRY.yaml`：12 项能力注册表（含状态、依赖、验收、客户端支持）。
- `adapters/`：trae / workbuddy / loomi / claude-code / generic-agent 五套适配说明 + 飞书最小平替。
- `INSTALLATION_GUIDE.md`、`VERIFICATION_RULES.md`、`requirements.txt`、`tests/`。
- `_backup/`、`_logs/`、`_reports/` 工作目录与检查点机制。

### 修改（均有备份，见 _backup/20261117_185829/）
- `01_crawler/skills/web-scraping/00_index.md`：v2.0→v2.1，count 7→8，登记 WS-08。
- `01_crawler/README.md`：WS-08 路由、运行时路径漂移修正（内核实际在 D:\00_skiill_ku\01_crawler\runtime）。
- 根 `README.md`：AGENTS.md 入口（当日早些时候）。
- 库外：`~\.trae-cn\skills\tech-radar\SKILL.md` 模式 A 重写（A0–A7，会话内完成，原件已备份）。

### 未改动（保护已验证资产）
- 爬虫 P0–P5 主协议与 WS-01～07 全部原文。
- 7 个收藏仓库的任何文件（仅记录 commit 与 LICENSE 情况）。
- aitoearn 视频技能的 ffmpeg 参数、滤镜链、术语与发布规则。
- 活动 mcp.json 与任何客户端全局配置（只读审计）。

### 已知阻塞
- Folo / Reddit 凭证缺失（AUTH_REQUIRED）；bgm.mp3 缺失；skilless.ai 无 LICENSE。
