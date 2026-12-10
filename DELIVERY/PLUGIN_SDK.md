# 插件 SDK 规范

## 1. 最小插件

```
ksk_plugins/
└── my_plugin/
    ├── plugin.yaml
    └── plugin.py
```

`plugin.yaml`：

```yaml
api_version: "1"
plugin:
  id: vendor.my_plugin          # 全局唯一
  name: 我的能力
  version: 0.1.0
  description: 一句话
  author: your-name
  license: MIT
  enabled: true
  permissions: [filesystem]     # 声明用途，非内核强制
  requires: []                  # Python 依赖模块名，缺了会 BLOCKED
  capabilities:
    - id: vendor.my_capability
      name: 统计
      entrypoint: python:ksk_plugins.my_plugin.plugin:run
      input_schema: {text: string}
      output_schema: {chars: integer}
      timeout: 30
      permissions: []
```

`plugin.py`：

```python
def run(input_data: dict, ctx) -> dict:
    text = str(input_data.get("text") or "")
    if not text:
        raise ValueError("text is empty")
    out = ctx.output_dir("my_plugin")       # 工作流内独立目录
    (out / "result.json").write_text('{"chars": %d}' % len(text), encoding="utf-8")
    return {"chars": len(text)}
```

## 2. 执行契约

- 入参：`input_data`（已完成 `$ref/$input` 解析）、`ctx`（workflow_id/task_id/workspace/store/log）。
- 返回：可 JSON 序列化的 dict；写入 `ctx.output_dir(<name>)` 的产物会被保留。
- 异常：普通异常按注册表 `retry_policy` 重试；`ValueError` 等业务错误不会被伪装成成功。
- 禁止：修改其他任务的输出目录；读取环境变量中的密钥并写日志；依赖核心私有函数。

## 3. 能力如何进入调度

注册表自动合并插件清单后，能力与内置能力完全同权：DAG 依赖、超时、重试、
审批、`SKIPPED/PARTIAL_SUCCESS`、事件记录都生效。无需修改 `planner.py`，但需要
某个域的 Planner 模板引用该能力 ID（或通过 `ksk run` 的自定义计划调用）。

示例验证：`tests/test_ksk_plugin_sdk.py` 用真实 DAG + Executor 跑了
`demo.word_count`，并覆盖 api_version 不兼容、缺依赖、禁用、遮蔽核心四类错误。

## 4. 生命周期

| 动作 | 方式 | 状态 |
|---|---|---|
| 安装 | 放入 `ksk_plugins/<id>/` | 自动发现 |
| 禁用 | `plugin.enabled: false` | `DISABLED` |
| 依赖缺失 | `requires` 不满足 | `BLOCKED` + 明确错误 |
| 版本不兼容 | `api_version != "1"` | `INVALID` |
| 卸载 | 删除目录 | 下次加载消失（产物保留） |
| 升级 | 改 `version` 与代码 | 重新加载 |

## 5. 隔离与限制（如实声明）

- 插件与核心**同进程**运行，没有子进程/容器沙箱。
- `permissions` 会展示在 `ksk plugins sdk` 与注册表校验中，但**不是**操作系统级限制。
- 插件可以 import 任意已安装模块；只应安装可信插件。
- 插件不能覆盖核心能力 ID（注册表直接报错）。
- 插件目录不在 Git 里时仍可加载（`KSK_PLUGIN_DIR` 指向外部目录），便于私有插件。
