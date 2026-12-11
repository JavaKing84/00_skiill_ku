# Phase 2 路线图

## 已完成（本轮）

- Coding Agent 执行内核、工具、状态机、审批/取消/超时/恢复；
- bwrap 插件隔离与安全测试；
- 视频语义层（真实模型缺失时 UNOBSERVED）；
- 学院模型矩阵脚本 + 真实 401 证据；
- 可管理控制台（Token/root 白名单/审批/取消）；
- 历史 drawtext 阻塞解除，并修复两处渲染 Bug；
- CI 配置与本地全量测试。

## 下一阶段（按价值排序）

1. **接入真实 LLM 驱动 Coding Agent**：拿到学院或 DeepSeek 凭据，用同一 Toolbox/状态机
   跑 Plan/Act 循环；保留 ScriptedModel 仅作回归测试。验收：模型自主修复一个真实 Bug。
2. **视觉模型**：确认学院模型多模态能力；若否，接入本地轻量视觉模型（RTX 4060 显存内），
   把 `UNOBSERVED` 变为 `OBSERVED`；在此之前不改口径。
3. **沙箱加固**：seccomp/白名单执行器、独立 UID、资源 cgroup；当前是能力边界不是多租户隔离。
4. **techradar.db**：确认数据来源与授权，提供可复现采集或官方 dump；否则维持 BLOCKED_DATA，
   不生成伪业务数据。
5. **CI 真实运行**：推送后观察 GitHub Actions 结果；修复 runner 差异（bwrap 通常不可用，
   沙箱测试应 BLOCKED 而非 FAIL）。
6. **控制台体验**：创建表单、事件时间线、审批提示；仍不引入大型前端框架。

## 明确不做

- 不把 ScriptedModel 的结果宣传为“大模型自主开发”。
- 不把统计规则改名为“视觉理解”。
- 不用假 `techradar.db` 换绿色测试。
- 不声称进程内插件具备安全隔离。
