---
name: wk-ship
description: "Run a post-coding quality pipeline on current uncommitted changes inside this wk-initialized repository: baseline verification, wk-opti minimal cleanup, governance-sync check, and independent read-only wk-review with a bounded fix-and-verify loop. Does not auto-commit (hand off to wk-commit after user confirmation). Do not use on clean working trees or for full-repo refactors/perf programs (use wk-perf/wk-audit-cpp)."
---

# wk-ship（写完代码一键收尾流水线：快检 → opti → 治理同步 → review 收敛）

本技能为 `wk-kit` 托管的项目级薄入口。请勿直接编辑本文件；项目特有规则请写入 `.agents/wk-overrides/wk-ship.md`。

**边界与授权**：
- 用户显式调用 `wk-ship` 即视为授权：对本次改动中确认的问题实施最小精简/修复补丁并运行验证。
- **严禁自动提交与改写暂存区**：不执行 `git commit`、`wk-commit`、`git add` 或破坏性 Git 操作（`reset --hard` / `amend` / `rebase`）；严禁扩散重构无关存量代码或回退无关用户修改。
- **冲突优先级与止损**：`正确性/安全/契约（wk-review） > 去封装/微优化（wk-opti）`。若 `wk-review` 反对某次 `wk-opti` 精简，直接回退该精简并记为权衡，绝不回环重跑 `wk-opti`。任一阶段无法收敛或 `wk-review` 判定 `blocked` 时立即中止并交由人工拍板。

## 1. 范围锁定与分流
1. 读取 `AGENTS.md`、`docs/generated/repo-index.json`（重点 `validation.commands`、`wk.perf`、`wk.audit`、`agent.commit_gate`）及 `.agents/wk-overrides/wk-ship.md`（若存在）。
2. 运行 `git status --short`、`git diff --stat` 与 `git diff --cached --stat` 锁定待收尾范围：
   - 无未提交业务改动：直接汇报并结束。
   - 存在已暂存（staged）改动：记录并在最终报告中提醒用户提交前重新核对暂存区（避免修复后工作区与暂存区不一致）。
   - 纯文档/纯配置改动（无可执行源码）：标记**快路径**，跳过阶段一 `wk-opti`。

## 2. 编排执行步骤
1. **基线快检（先对后优）**：
   - 运行受影响单测/冒烟测试或构建检查（优先 `wk.perf.smoke_test_cmd` 或聚焦单测）；若基线失败且无法通过最小修复恢复，立即中止（`blocked`），不在不可工作代码上做优化。
2. **阶段一：`wk-opti` 局域精简（源码改动执行；默认不跑重型 worktree benchmark）**：
   - 按 `.agents/skills/wk-opti/SKILL.md` 执行增量静态检查与源码级诊断。
   - **自动修改边界**：仅自动实施**不改变对外 API/行为契约**的局域明确 **P0** 与低风险 **P1**；涉及接口变更、跨模块改造或设计权衡的 P1 与全部 P2 仅记录建议，不自动改（发现系统性瓶颈则提示转交 `wk-perf`）。
   - 若实施了补丁，重跑受影响测试确认无回归。
3. **阶段二：治理同步与证据打包（审查前置，避免审后改文件）**：
   - 按 `AGENTS.md` 的 `governance-sync` 复核 6 份受控治理文档，有事实变更则一并补齐并验证。
   - 汇总改动清单、测试结果与静态扫描摘要，作为下游证据输入。
4. **阶段三：`wk-review` 独立审查与修复收敛（普通改动最多 2 轮，高风险最多 3 轮）**：
   - 优先在**独立只读上下文或 subagent** 中按 `.agents/skills/wk-review/SKILL.md` 审查当前全部未提交改动（含未跟踪新增源码与阶段二治理文档更新），同时传入阶段二汇总的验证证据，避免下游重复跑全量检查。
   - **`request-changes`**：主上下文仅针对 P0/P1 最小修复并重跑受影响测试，随后发起下一轮只读增量复核（逐条核销上轮问题并只审增量 diff）。
   - **`approve`**：若本阶段实施过修复，补跑一次 `repo-index.json` 完整验证命令（如 `validation.commands` / `full_test_cmd`）确认最终全绿；此后不再修改任何文件。
   - **`blocked` 或达轮次上限仍有阻塞项**：立即中止，转入阻塞汇报。

## 3. 交付要求
- **收尾通过（`ready-to-commit`）**：输出统一摘要——改动范围、是否触发快路径、基线与最终验证结果、`wk-opti` 精简项与延后建议、`wk-review` 轮次与 `approve` 结论、治理文档复核结论、暂存区核对提醒（如有），并提示可按需调用 `wk-commit`。
- **中途阻塞（`blocked`）**：标明中止阶段、未解 P0/P1 清单或失败验证输出，以及最小人工决策建议。
