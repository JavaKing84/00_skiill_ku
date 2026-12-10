# 架构对比：2.0 → 2.1 → 2.2

## 1. 总览

| 维度 | 2.0 | 2.1（授权解耦） | 2.2（本阶段） |
|---|---|---|---|
| 视频 DAG | 9 步 | 11 步（+music/publish，可选 revise） | 不变，可选任务语义修正 |
| 授权 | Editorial 硬门禁 | 独立 `licensing.py` + `publish.py` | 不变 |
| 失败语义 | FAILED 一刀切 | `BLOCKED(GAP:)` 保留计划 | 可选失败 → `SKIPPED` + `PARTIAL_SUCCESS` |
| 注册表 | 46 项 / 17 runtime | 49 / 20 | 50 / 21（含插件示例） |
| 扩展 | 改 YAML | 改 YAML | `ksk_plugins/*/plugin.yaml` 自动发现 |
| 模型 | DeepSeek/OpenAI，超时 120s 固定 | 不变 | 双学院模型 + provider 超时 + 分阶段探测 |
| 入口 | CLI + MCP | +`ksk license` | +`ksk serve` 只读看板、`ksk plugins` |
| 测试套件 | 13 | 16 | 21（+college/plugin/webui/partial/60s 等） |

## 2. 代码级差异

| 文件 | 2.0 | 2.1/2.2 |
|---|---|---|
| `video/editorial_qc.py` | 授权写入 `hard_reasons` | 授权只做展示，不参与评分 |
| `video/pipeline.py` | 单素材失败 `raise`；无音乐/发布 | 素材级隔离；`plan_only`；music/publish/revise |
| `video/materials.py` | `ok = not errors` | `ok = bool(results)` + 每条记录授权 |
| `video/storyboard.py` | 无节拍；无平面模式 | `beat_grid` 吸附；`mode=plan_only` |
| `planner.py` | 9 任务 | 11/12 任务，music/storyboard/publish 接线 |
| `executor.py` | 只有异常 | `CapabilityBlocked` + `GAP_BLOCK_PREFIX` |
| `dag.py` | 失败必 FAILED | 可选失败 SKIPPED；GAP 阻断不重跑 |
| `state.py` | 无替换/部分成功 | `update_workflow_inputs`、`reset_workflow_tasks`、`PARTIAL_SUCCESS` |
| `router.py` | 固定 120s；探测只报错 | provider 超时；stage=dns/network/http/config |
| `registry.py` | 仅核心 YAML | 合并插件能力、防遮蔽、插件健康段 |
| 新增 | — | `licensing.py`、`video/{music,publish,revision}.py`、`plugins.py`、`webui.py`、`ksk_plugins/` |

## 3. 行为差异（可验证）

| 场景 | 2.0 | 2.2 | 验证 |
|---|---|---|---|
| 1/10 素材损坏 | 整体失败 | 其余继续 | degrade A |
| 音乐未知 | 无音乐阶段 | 分析保留、不入片、不阻断 | degrade B |
| 全部受限 | Storyboard 抛错 | plan_only EDL + 缺口报告 + BLOCKED | degrade C |
| 已授权目录 | 无概念 | 正常 + 发布通过 | degrade D |
| 未授权草稿 | 无概念 | 可出片、发布阻断、工程保留 | degrade E |
| 替换素材 | 只能新建 | `replace_assets` 整链重算 | degrade F |
| 可选任务失败 | FAILED | SKIPPED + PARTIAL_SUCCESS | `test_ksk_partial` |
| 主模型超时 | 无备用语义 | 自动切换并记录 | `test_ksk_college_models` |

## 4. 迁移影响

- 旧调用 `video_produce` 不变；新增任务由 planner 自动加入。
- 旧测试的 `9 步` 断言更新为 `11 步`。
- `video_final` 在无素材时从异常变为 `BLOCKED`，下游保持 `BLOCKED`。
- 未改数据库 schema 主体，仅新增写入字段语义；旧库可直接打开。
