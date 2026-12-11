# 能力注册规范（Capability Registry）

## 1. 文件

- 核心：`CAPABILITY_REGISTRY.yaml`
- 插件：`ksk_plugins/<plugin_id>/plugin.yaml`（可用 `KSK_PLUGIN_DIR` 覆盖根目录）
- 加载：`ksk_platform/registry.py`（核心优先，插件不得遮蔽核心 ID）

## 2. 一条核心能力的必填字段

```yaml
- id: video.shot_select
  name: 镜头选择与叙事匹配
  domain: video
  description: 按叙事节点选择镜头并给出评分与理由
  entrypoint: python:ksk_platform.video.pipeline:shot_select_cap
  input_schema: {catalog: array, brief: object, goal: string}
  output_schema: {selection: object}
  dependencies: [video.story_brief]
  required_plugins: []
  required_models: []
  permissions: [filesystem]
  timeout: 600
  retry_policy: {max_retries: 1, backoff_sec: 1.0}
  fallback: []
  health_check: {type: python_import, module: ksk_platform.video.pipeline}
  acceptance_tests: [tests/test_ksk_video_director.py]
  status: PASS
  runtime: {enabled: true}
```

`status` 允许：`PASS / PARTIAL / BLOCKED / FAIL / DEPRECATED / NOT_TESTED / DISCOVERED`。
Planner 只接受 `PASS`；`PASS` 必须通过 `health_check`（否则 `validate()` 报错）。

## 3. 校验规则（`validate()`）

1. 能力 ID 唯一；`status` 合法。
2. runtime 能力必须包含全部 `REQUIRED_RUNTIME_FIELDS`。
3. `entrypoint` 必须是 `python:module:function` 且可导入、可调用。
4. `status=PASS` 的能力健康检查必须通过。
5. 插件错误只作为 warning + `plugins.errors`，不使核心能力集失效；遮蔽核心 ID 是 error。

## 4. 插件合并语义

```
核心 YAML → 插件清单（按目录排序）
重复 ID：核心赢，插件报错
插件 entrypoint 不可导入：该插件 BLOCKED，能力不加载
requires 缺模块：该插件 BLOCKED，错误写明缺什么
enabled: false：DISABLED，静默跳过
```

## 5. 查询

```bash
ksk capabilities                 # 全部
ksk capabilities --domain video  # 按域
ksk plugins sdk                  # 插件 SDK 健康
```

MCP：`ksk_capabilities` / `ksk_plugin_list` / `ksk_plugin_check`。

## 6. 健康检查类型

- `python_import`：导入模块即视为可用（当前唯一远程可执行检查）。
- 其他类型保留给未来（HTTP 探活、模型 ping），未实现的不写入 `PASS` 条目。
