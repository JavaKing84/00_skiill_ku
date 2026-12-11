# 插件安全隔离

## 1. 运行时选择

| 运行时 | 触发条件 | 边界 |
|---|---|---|
| `bwrap`（默认） | 插件未声明 `isolation: inprocess` 且 bwrap 可用 | 只读项目根、仅工作区可写、默认断网、PID/IPC/UTS 命名空间、超时、RLIMIT |
| `subprocess` | bwrap 不可用或显式选择 | 仅超时/环境隔离，**无文件/网络边界** |
| `inprocess` | 可信内置或插件显式声明 | 无隔离，同宿主进程 |

`ksk_platform/sandbox.py` 的 `runtime_health()` 输出现状，不把 subprocess 说成沙箱。

## 2. 权限

```yaml
plugin:
  permissions: [read, network]   # write 指项目根写；工作区始终可写
  isolation: bwrap
```

| 权限 | 强制方式 | 备注 |
|---|---|---|
| 工作区写入 | `--bind workspace` | 唯一可写目录 |
| 项目根写入 | 只读 bind | 越权写返回 EROFS |
| 宿主读取 | 仅 bind 项目根/系统目录 | `/home`、`/etc` 不可见 |
| 网络 | 无 `network` → `--unshare-net` | 有权限才保留宿主网络 |
| 超时 | `subprocess.run(timeout)` + kill | 实测 <4s 返回 |
| 内存 | 子进程 `RLIMIT_AS=1GiB` | 子进程内设置 |
| 进程数 | `RLIMIT_NPROC=64` | |
| 外部命令 | — | **未过滤，明确不声明已实现** |

## 3. 实测证据（`tests/test_ksk_sandbox.py`，13 项）

- 工作区写入成功，产物真实落盘；
- 写项目根：`OSError: Read-only file system`，且无残留文件；
- 读 `/etc/shadow`：文件不存在（未挂载）；
- 默认网络：连接被拒；显式 `network` 权限：连接成功；
- 睡眠插件超时被终止；
- 崩溃插件只返回 `plugin_error`，宿主存活；
- 健康检查明确 `external_commands: False`。

`tests/test_ksk_plugin_sdk.py` 进一步验证 `demo.word_count` 通过真实 DAG 在沙箱中执行并落盘。

## 4. 限制（必须如实告知）

1. 同 UID 运行，不是多租户安全沙箱。
2. 未使用 seccomp，插件仍可 fork 子进程（受 NPROC/内存限制）。
3. 外部命令执行未过滤。
4. 插件仍可 import 项目内模块（项目根只读可见），这是 import 入口所需。
5. 若宿主禁用 user namespace，bwrap 会失败，运行时自动降级 subprocess 并在
   健康信息中暴露真实边界。
