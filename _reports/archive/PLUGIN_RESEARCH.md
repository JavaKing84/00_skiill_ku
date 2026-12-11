# 外部插件与 DSH 生态核查（2026-12-09）

核查方法：GitHub REST API 实时读取 stars/forks/license/pushed_at/archived；DSH 插件市场用公开网页检索。所有数字为本次实测，不采用记忆值。

## 1. 候选项目实测

| 项目 | Stars | Forks | License | 最近 push | 决策 |
|---|---:|---:|---|---|---|
| [yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp) | 214,193 | 19,061 | Unlicense | 2026-12-09 | 可选；仅用于合法素材下载，默认不安装（network 权限） |
| [modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk) | 25,109 | 4,226 | MIT | 2026-12-01 | 参考协议；本项目直接实现 stdio JSON-RPC，避免额外依赖 |
| [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) | 27,376 | 2,371 | MIT | 2026-11-25 | 可选；用于词级 ASR/对白切点，默认不安装 |
| [Breakthrough/PySceneDetect](https://github.com/Breakthrough/PySceneDetect) | 5,796 | 621 | BSD-3-Clause | 2026-12-05 | **已采用**（`scenedetect==0.6.7.1`），镜头切分主链路 |
| [opencv/opencv-python](https://github.com/opencv/opencv-python) | 5,483 | 1,060 | MIT | 2026-11-25 | **已采用**（headless 4.14），人脸/画面统计可选 |
| [python-pillow/Pillow](https://github.com/python-pillow/Pillow) | 14,058 | 2,701 | HPND/NOASSERTION | 2026-12-09 | **已采用**（12.3.0），帧统计/联系表 |
| [numpy/numpy](https://github.com/numpy/numpy) | 33,692 | 13,111 | BSD-3-Clause/NOASSERTION | 2026-12-08 | **已采用**（2.5.5），帧差/统计 |
| [FFmpeg/FFmpeg](https://github.com/FFmpeg/FFmpeg) | 69,130 | 14,921 | LGPL/GPL（取决于构建） | 2026-12-09 | **已采用**：imageio-ffmpeg 7.0.2 完整静态构建 + ffprobe |
| [yaml/pyyaml](https://github.com/yaml/pyyaml) | 2,995 | 657 | MIT | 2026-11-20 | **已采用**（6.0.4），注册表/配置 |

原始 JSON 证据：`.ksk/cache/plugin_metadata.json`（运行时生成）。

**2026-12-10 复验（同一 GitHub REST API）**：yt-dlp 214,430 / 19,091；MCP Python SDK 25,115 / 4,229；
faster-whisper 27,398 / 2,374；PySceneDetect 5,802 / 621；opencv/opencv 91,969 / 57,158（Apache-2.0；
本项目用的是其 Python 包 opencv-python，MIT）；Pillow 14,066 / 2,702；numpy 33,695 / 13,115；
FFmpeg 69,175 / 14,934；PyYAML 2,996 / 657。全部 `archived=false`，pushed_at 均在 90 天内。
表中数字为 2026-12-09 快照，复验只更新观测值，不改变选型结论。

### 1.1 采用标准

1. GitHub Stars 500+（优先 1000+）；
2. 最近 90 天有 push；
3. 明确许可证；
4. 可本地运行（Ubuntu 24.04），不强制 GPU/云账户；
5. 有 CLI / Python API / MCP 任一可复用入口；
6. 不引入 DSH 内部运行时依赖；
7. 安装动作必须可回滚，且需要显式批准。

PySceneDetect、OpenCV、FFmpeg 满足；yt-dlp、faster-whisper 满足但默认不装；MCP SDK 满足但本项目为避免版本冲突不引入。

## 2. DSH 插件市场核查

公开检索结果：

- [DSH Market Pro](https://dsh-market-pro.com/) 自称第三方 DeepSeek Harness 插件/技能/MCP 目录，索引 32,855 个插件仓库、100 个精选技能、200 个精选 MCP（数据截至 2026-12-07）。
- [dsh.so](https://www.dsh.so/artifact/dsh-skill-mcp-board/)、[DSH Plugin Store](https://www.dshplugin.store/)、[awesome-dsh-plugin](https://awesome-dsh-plugin.com/p/Max-Null/dsh-skill-mcp-center/) 索引了数万个 DSH 插件仓库。
- DSH 是 DeepSeek Harness，架构为“一切皆插件”，由 Cordis 驱动；插件通常是 Cordis 包，而不是通用 MCP Server。
- 代表插件如 `dsh-skill-mcp-center`、`dsh-market` 是 DSH 内部技能/MCP 管理 UI，依赖 DSH 宿主，不能直接搬到 Trae。

结论：

- **不移植 DSH 运行时**，不把 Cordis 插件当 Trae 原生插件。
- DSH 市场里可复用的价值主要是“上游通用项目”的索引，不是插件二进制本身。
- 本项目优先接入标准 MCP / Python 包 / CLI；DSH 专属插件只作为选型线索，必须回查上游 GitHub 仓库后再决定。

## 3. 插件管理器策略

- 目录：`ksk_platform/config/plugins.yaml`（12 项）。
- 检查：pip 模块、系统命令、远程 API 环境变量、git vendor 目录。
- 安装：默认 dry-run；真实安装需 `approve=True`，声明 permissions 的插件还需 `allow_permissions=True`。
- 回滚：git 插件备份/恢复；pip 安装失败卸载新出现的发行版；系统工具不自动 sudo。
- 锁：`.ksk/plugin-lock.json`。
- 远程 MCP/API 只生成配置候选，不写密钥。
- 冲突：按 `provides` 检测重复提供者。

## 4. 本机工具链结论

- Trae CN 自带 `ffmpeg 6.1.1` 是裁剪构建：无 `mjpeg`、`volume`、`volumedetect`、`loudnorm`、`setpts`、`drawtext`；不能承担主渲染。
- 运行时使用 imageio-ffmpeg 的 `ffmpeg 7.0.2` 完整构建；ffprobe 使用 Trae 自带 `6.1.1`（仅 `-show_format/-show_streams` 探测）。
- `tool_env()` 在 `<runtime>/bin` 建立 `ffmpeg`/`ffprobe` 链接并注入子进程 PATH，保证旧脚本不改代码即可跑。
- Windows：优先 PATH；`tool_env()` 在无符号链接权限时生成 `.cmd` shim；不硬编码 Windows 路径到通用执行器。

## 5. 未采用/阻塞项

| 项目 | 状态 | 原因 |
|---|---|---|
| yt-dlp | 未安装 | network 权限；未经用户逐次批准 |
| faster-whisper | 未安装 | 模型体积/下载；无词级 ASR 时连续性检查如实 UNKNOWN |
| DSH 插件 | 未移植 | 依赖 Cordis/DSH 宿主；不是 Trae 原生格式 |
| aitoearn MCP | 未配置 | 需要商业密钥；发布保持人工批准 |
| DeepSeek API | 未配置 | 无 API key；本地规则规划可用，费用为 0 |
| OpenAI-compatible vision | 未配置 | 无视觉模型；不把文本模型伪装成视觉模型 |
