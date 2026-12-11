# Trae 适配说明（2.0 实测口径）

## 1. 技能发现

- Trae CN 技能目录：`~/.trae-cn/skills/<name>/SKILL.md`，按 frontmatter `name`/`description` 触发。
- 库内 `skills/` 是标准入口；`02_video/SKILL.md` 是 canonical 规则。
- 2.0 起，视频/任务/能力优先通过 **MCP 工具**调用，不再依赖模型手工读几十个 SKILL.md。

## 2. MCP Server（本仓库实现）

```bash
# 手工启动（stdio；Trae 会以同样方式拉起）
scripts/ksk-mcp
```

- 协议：JSON-RPC 2.0 / MCP `2024-11-05`，newline-delimited stdio。
- 工具：15 个（doctor/capabilities/plan/run/video_produce/video_analyze/status/resume/pause/cancel/approve/model_status/plugin_*）。
- 证据：`tests/test_ksk_mcp.py`（initialize/tools list/tools call/ping/error）与
  `tests/test_ksk_mcp_video.py`（真实视频生产到 SUCCEEDED）。

## 3. Trae 配置

```bash
scripts/ksk install-trae          # 只写候选
scripts/ksk install-trae --apply  # 备份并合并 ~/.trae-cn/mcp.json
```

候选结构：

```json
{
  "mcpServers": {
    "00-skill-ku": {
      "command": "<repo>/.venv/bin/python",
      "args": ["-m", "ksk_platform.mcp_server"],
      "cwd": "<repo>",
      "env": {"KSK_RUNTIME_DIR": "<repo>/.ksk", "PYTHONPATH": "<repo>"}
    }
  }
}
```

- 部分 Trae 版本在 UI/globalStorage 管理 MCP，不直接读 `~/.trae-cn/mcp.json`；此时按相同
  command/args/env 在 MCP 设置中添加即可。
- 不修改活动配置，除非显式 `--apply`（有 `.bak` 备份）。
- 重启 Trae 后检查工具列表；未出现时先看 MCP 日志与 `scripts/ksk-mcp` stderr。

## 4. 推荐使用

```text
检查所有专业能力              -> ksk_capabilities / ksk_doctor
分析这个参考视频              -> ksk_video_analyze
使用我的素材做 60 秒宣传片     -> ksk_video_produce
检查任务执行状态              -> ksk_status
恢复上次失败的工作流          -> ksk_resume --retry-failed
安装/检查插件                 -> ksk_plugin_list / ksk_plugin_check
```

## 5. 边界

- 不自动公开发布视频；发布只 dry-run/人工批准。
- 没有视觉模型时不看帧；没有 ASR 时不假装知道台词切点。
- 真实素材授权状态必须由用户给出；测试 sidecar 的 `owned` 只适用于合成素材。
