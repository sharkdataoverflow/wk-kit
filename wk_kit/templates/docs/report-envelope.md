---
schema_version: 1
doc_type: perf-report
workflow: wk-perf
run_id: <run-id>
repo_head: <repo-head>
scope: module-scope(<path-or-module>)
status: success
related_plan: docs/exec-plans/active/<TODO-ID>.md
artifacts:
  summary: docs/reports/perf/<run-id>/comparison.json
---

# 工作流报告：<标题>

## 1. 目标与范围

- 关联计划卡：
- 范围与基线修订：
- 目标指标 / 审计目标：
- 护栏指标 / 约束条件：

## 2. 环境与覆盖基线

- 工具与构建模式：
- 覆盖统计 / 采样设置（warmup、runs、环境）：
- 排除项与已知盲区：

## 3. 核心证据与结论

- 最终判定（与 Frontmatter `status` 一致）：
- 核心对比表 / 分级缺陷摘要：
- 主导根因与关键证据路径：

## 4. 变更与执行记录

- 源码改动摘要（只读审计填“无源码改动”）：
- 保留的测试 / 基准资产：
- 两级功能验证或静态核实结论：

## 5. 风险、限制与回滚

- 副作用、护栏变化或未验证风险：
- 是否触发回滚及回滚后 `git status`：

## 6. 复现命令与后续计划

```bash
<command>
```

- 后续执行计划（`docs/exec-plans/active/`）：
