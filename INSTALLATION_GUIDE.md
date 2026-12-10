# INSTALLATION_GUIDE.md — 00_skiill_ku 2.0 安装与 Trae 接入

适用：Ubuntu 24.04（主）、Windows（兼容）、macOS（未实测）。
原则：隔离环境；不自动 sudo；不改活动配置除非显式 `--apply`；每步有验收。

## 1. 前置

| 组件 | 要求 | 验证 |
|---|---|---|
| Python | 3.10+（实测 3.12.3） | `python3 --version` |
| Node.js | 可选；旧 07_bossauto/部分工具需要 | `node -v` |
| Git | 任意近期版本 | `git --version` |
| FFmpeg | 完整构建（含 mjpeg/volume/loudnorm/setpts） | `ffmpeg -filters | grep volume` |
| ffprobe | 能 `-show_format -show_streams` | `ffprobe -version` |

系统没有 FFmpeg 时，安装脚本会用 `imageio-ffmpeg` 的完整静态构建（pip 包内自带），
不需要 sudo。Trae CN 自带的 `ffmpeg 6.1.1` 是裁剪版，仅可作 ffprobe 探测，不能主渲染。

## 2. 安装

```bash
cd 00_skill_ku
bash scripts/install.sh
```

脚本执行：

1. 创建 `.venv`；
2. `pip install -r requirements.txt`（固定版本：PyYAML 6.0.4、numpy 2.5.5、Pillow 12.3.0、opencv-python-headless 4.14.0.94、scenedetect 0.6.7.1、imageio-ffmpeg 0.6.0、av 19.0.2、requests 2.34.2）；
3. 解析 ffmpeg/ffprobe，在 `.ksk/bin` 建立链接；
4. 跑 `ksk doctor`。

Windows：

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:KSK_FFMPEG = "C:\ffmpeg\bin\ffmpeg.exe"
$env:KSK_FFPROBE = "C:\ffmpeg\bin\ffprobe.exe"
.\.venv\Scripts\python.exe -m ksk_platform.cli doctor
```

## 3. Trae / MCP 接入

```bash
# 只生成候选（默认，不改活动配置）
scripts/ksk install-trae

# 备份并合并到 ~/.trae-cn/mcp.json（显式操作）
scripts/ksk install-trae --apply
```

生成的配置：

```json
{
  "mcpServers": {
    "00-skill-ku": {
      "command": "<repo>/.venv/bin/python",
      "args": ["-m", "ksk_platform.mcp_server"],
      "env": {"KSK_RUNTIME_DIR": "<repo>/.ksk"}
    }
  }
}
```

- 若 Trae 版本从 UI 管理 MCP，请在 MCP 设置里按同样 command/args/env 添加；仓库同时提供
  `mcp/trae_mcp_candidate.json` 模板。
- 重启 Trae 后，工具列表应出现 `ksk_doctor`、`ksk_video_produce` 等 15 个工具。
- 若工具未出现：先手工运行 `scripts/ksk-mcp`，确认 stderr 无异常；再用
  `tests/test_ksk_mcp.py` 验证协议。

## 4. 第一次验收

```bash
scripts/ksk doctor
scripts/ksk capabilities --domain video
scripts/ksk models

.venv/bin/python tests/test_ksk_registry.py
.venv/bin/python tests/test_ksk_state.py
.venv/bin/python tests/test_ksk_dag.py
.venv/bin/python tests/test_ksk_intent.py
.venv/bin/python tests/test_ksk_mcp.py
.venv/bin/python tests/test_ksk_video_e2e.py

# 全量（旧套件 + 平台/视频）
.venv/bin/python tests/run_all.py
```

`run_all.py` 的 `BLOCKED`（退出码 3）表示缺本地 `techradar.db` 或客户端壳/规则，
不是代码失败；不要把它改写成 PASS。

`doctor` 关注：

- `registry_validation.ok = true`；
- `ffmpeg/ffprobe` 路径存在；
- `plugins` 必需项（PyYAML/numpy/Pillow/PySceneDetect/FFmpeg）ok；
- `models` 中未配置的 provider 显示 `UNCONFIGURED`，不是 FAIL/PASS。

## 5. 模型配置（可选）

环境变量（只写名字，不写值到仓库）：

```bash
export DEEPSEEK_API_KEY=...        # 文本；默认 deepseek-chat / deepseek-reasoner
export OPENAI_API_KEY=...          # 可选视觉/兼容端点
export OPENAI_BASE_URL=...         # 可选 OpenAI 兼容 base_url
```

- 没有密钥时，规划/选镜使用本地规则，费用为 0；不会假装调用大模型。
- DeepSeek 默认 `supports_vision: false`；需要看帧时必须在
  `ksk_platform/config/models.yaml` 声明一个真实支持视觉的模型，否则 `NoVisionProvider`。
- 预算：`--budget-usd` 或工作流 context；超预算自动降级/失败，不静默超支。

## 6. 插件安装

```bash
scripts/ksk plugins list
scripts/ksk plugins health
scripts/ksk plugins check yt-dlp
scripts/ksk plugins install yt-dlp --dry-run          # 默认就是 dry-run
scripts/ksk plugins install yt-dlp --no-dry-run --approve --allow-permissions
```

- 声明 `network/secrets/publish` 权限的插件必须 `--allow-permissions`。
- 系统工具（ffmpeg）只提示，不自动 sudo。
- 远程 API/MCP 只生成配置候选，不写密钥。
- 安装失败会回滚（pip 卸载新发行版 / git 恢复备份）。

## 7. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `ffmpeg not found` | 系统未装、pip 包缺失 | `bash scripts/install_tools.sh`；或设 `KSK_FFMPEG` |
| `Unknown filter 'volume'` | 用了 Trae 裁剪版 ffmpeg | 让 `.ksk/bin/ffmpeg` 指向 imageio 完整构建；不要删链接 |
| `frame extraction failed ... mjpeg` | 同上，裁剪版无 mjpeg | 同上 |
| `techradar` BLOCKED | 克隆缺 `06_techradar/data/techradar.db` | 从备份恢复数据库；不要伪造情报 |
| `design` BLOCKED | 克隆没有 `04_design/` | 单独 clone 后再迁移；不要假装有 |
| MCP 工具不出现 | Trae 未重启/未注册 | `scripts/ksk install-trae --apply` 后重启；或 UI 手工添加 |

## 8. 更新 / 卸载 / 回滚

```bash
bash scripts/update.sh            # 更新依赖 + 跑核心测试
bash scripts/update.sh --pull     # 先 git pull --ff-only
bash scripts/uninstall.sh         # 删除 .venv，保留 .ksk
bash scripts/uninstall.sh --purge # 同时删除 .ksk（数据库/工作区/渲染产物）
```

- `install-trae --apply` 会在 `~/.trae-cn/` 留 `mcp.json.bak.<timestamp>`。
- 视频产物在 `.ksk/workspaces/`；删除前先备份所需成片。
- 旧业务脚本未被移动或改写；回滚运行时只需删除 `.venv`/`.ksk`。
