# dsh 适配说明（DeepSeek Harness，本机实测）

dsh 的插件树是「bundle 层 + 用户 patch 层」按序合成的：`$DSH_HOME/profiles/<name>/cordis.patch.yml`
里的 `insert` 列表就是用户层。把一个外部 MCP 服务接进来，正确做法是往这一层插一行，
而不是改 bundle。

## 1. 一条命令接入

```bash
scripts/ksk install-dsh            # 只写候选：.ksk/dsh_patch_candidate.yml
scripts/ksk install-dsh --apply    # 备份并追加到 ~/.dsh/profiles/web/cordis.patch.yml
scripts/ksk install-dsh --apply --profile tui   # 换 profile
```

- 幂等：目标文件里已经有 `id: mcp-ksk` 时直接返回 `already-present`，不会重复追加。
- 备份：写入前落一份 `cordis.patch.yml.bak.ksk-<epoch>`。
- 重启 dsh 后生效；工具以 `mcp__ksk__*` 出现在模型工具列表里。

候选内容：

```yaml
- insert:
    - id: mcp-ksk
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: ksk
        transport: stdio
        command: '<repo>/.venv/bin/python'
        args: ['-m', 'ksk_platform.mcp_server']
        cwd: '<repo>'
```

## 2. 暴露的 15 个工具

`ksk_doctor`、`ksk_capabilities`、`ksk_plan`、`ksk_run`、`ksk_video_produce`、
`ksk_video_analyze`、`ksk_status`、`ksk_resume`、`ksk_pause`、`ksk_cancel`、
`ksk_approve`、`ksk_model_status`、`ksk_plugin_list`、`ksk_plugin_check`、`ksk_plugin_refresh`。

在 dsh 里带前缀调用：`mcp__ksk__ksk_doctor`、`mcp__ksk__ksk_video_produce`。

## 3. 反向：让 dsh 的多模态路由当 ksk 的视觉引擎

ksk 的视频语义层（`ksk_platform/video/semantics.py`）只在**声明了 `supports_vision` 且
凭据可用**的模型上运行。本机把 dsh 的 ocgo 跳板声明进来，一条路由同时喂饱两边：

```yaml
# ksk_platform/config/models.yaml
  ocgo:
    type: openai_compatible
    base_url: http://127.0.0.1:8788/go/v1
    base_url_env: OCGO_BASE_URL
    api_key_env: OCGO_API_KEY
    models:
      deepseek-v4.1-flash:
        kind: vision
        supports_vision: true
```

```yaml
routes:
  vision.image: [ocgo/deepseek-v4.1-flash, openai_compatible/gpt-4o-mini]
```

三件配套的事：

1. **`.env` 真的被加载**：`ksk_platform/config.py` 启动时读仓库根 `.env`（已存在的环境变量优先，
   不会被文件覆盖）。此前 README 让人复制 `.env.example`，但运行时从不加载，配好的 key 等于没配。
2. **`KSK_VISION_ENABLED=1`**：语义层是 opt-in 的。不设它，`material_ingest` 不会构造
   `RouterVisionProvider`，所有语义字段保持 `UNOBSERVED`——这是安全默认，不是缺陷。
3. **声明不是猜的**：`supports_vision: true` 之前做过三轮真实图像调用（纯色块、带文字的
   多色块、真实视频帧），确认返回内容与画面一致才写进配置。

## 4. 验证（本机实测口径）

```bash
# 模型路由：ocgo 应为 configured=true
scripts/ksk models | grep -A3 ocgo

# 视觉路由真调一次
.venv/bin/python - <<'PY'
import sys; sys.path.insert(0, '.')
from ksk_platform.config import DB_PATH
from ksk_platform.state import TaskStore
from ksk_platform.router import ModelRouter
r = ModelRouter(TaskStore(str(DB_PATH)))
res = r.complete('vision.image', [{'role':'user','content':'描述这张图'}],
                 images=['frame.jpg'], use_cache=False)
print(res['provider'], res['model'], res['text'][:80])
PY

# dsh 侧：工具是否挂上
dsh --profile web --dump-config | grep -A6 mcp-ksk
```

实测结果：`ocgo/deepseek-v4.1-flash` 对带随机字符串的色块图返回「蓝色、绿色、红色；ALVXFQ」，
随机串一字不差；对一个 10 秒真实视频镜头返回 OBSERVED 语义
（subjects=`['树','覆盖绿色草地或苔藓的小土丘','树根间的黑色洞口','石头',…]`，confidence 0.85）
——基线（无 provider）为 `UNOBSERVED: no vision provider configured`。

## 5. 边界

- 桥接只传 `tools`；dsh 的沙箱与审批仍归 dsh 管，ksk 不会绕过它。
- dsh 的 stdio 桥接会剔除凭据类环境变量，因此 ksk 的 key 由仓库 `.env` 自行加载，
  不要指望从 dsh 进程继承。
- `cwd` 必须是仓库根，否则 `.env`、`.ksk/` 与相对路径都会错位。
