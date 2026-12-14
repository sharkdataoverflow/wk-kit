---
name: wk-pi-flow
description: "Orchestrate a 3-stage cross-agent workflow inside this wk-initialized repository: host agent drafts and validates a plan card, delegates implementation plus build/format/wk-opti/governance checks to original pi CLI (streaming JSON progress), then runs an independent read-only host wk-review with up to 2 pi fix rounds. Does not auto-commit (hand off to wk-commit after user confirmation). Do not use for trivial 1-file edits or read-only audits."
---

# wk-pi-flow（方案编写 → pi 实施与验证 → 独立只读二审）

本技能为 `wk-kit` 托管的项目级薄入口。请勿直接编辑本文件；项目或本机特有配置（如 `pi` 路径、`--model`、`--thinking`、进度播报间隔或额外参数）请写入 `.agents/wk-overrides/wk-pi-flow.md`。

**边界与授权**：
- **两段式人工闸门**：阶段一产出执行计划卡后**必须暂停等待用户确认**，严禁未经确认直接调用 `pi` 改代码；阶段三通过后**严禁自动提交**（不执行 `git commit`、`wk-commit`、`git add` 或破坏性 Git 操作，且绝不提交 `docs/exec-plans/**`）。
- **工具边界**：调用原版 `pi`（默认 `pi` 或 `~/.local/bin/pi`）需访问 `~/.pi` 与网络，部分环境中的 `wk` 也位于沙箱外部；在沙箱宿主中运行这些命令时需显式申请本机执行权限。
- **状态与产物归属**：计划卡的 `status` 生命周期（`proposed → in-progress → completed`）由**主控**统一维护，禁止 `pi` 在阶段三通过前提前标为 `completed`；构建产物统一复用 `repo-index.json` 中 `wk.paths.scratch_root` / `validation.commands` 约定的单一构建目录（需干净构建时清空该目录重配，禁止每轮新建多个 `/tmp/wk-*` 目录）。

## 1. 阶段一：主控编写与校验方案
1. 读取 `AGENTS.md`、`docs/generated/repo-index.json`（重点 `validation.commands`、`wk.paths.scratch_root`、`wk.perf`、`agent.commit_gate`）及 `.agents/wk-overrides/wk-pi-flow.md`（若存在）。
2. 检查当前工作区（`git status --short`）与相关源码，按 `smallest-change` 与 `reuse-first` 设计方案：
   - 若工作区已存在前置未提交/未跟踪改动，在计划卡中登记“前置保护文件清单”，避免 `pi` 覆盖或回退；
   - 若受控治理文件（如 `docs/generated/repo-index.json`）已有未提交改动，向用户显式提示并在后续阶段注意按 hunk 隔离。
3. 使用 `wk template plan` 契约将方案落盘至 `docs/exec-plans/active/<ID>.md`（Frontmatter 填 `workflow: wk-pi-flow`、`status: proposed`，正文写清目标、受影响模块、前置保护清单、实现步骤、验证命令与回滚策略），运行 `wk validate --plan docs/exec-plans/active/<ID>.md` 确保通过。
4. 向用户汇报计划卡路径、核心要点及前置脏工作区提醒（如有），**暂停等待明确确认**后再进入阶段二。

## 2. 阶段二：委托原版 `pi` 实施与验证（跳过重型自审）
1. 解析 `pi` 命令（优先 `.agents/wk-overrides/wk-pi-flow.md` 指定路径与模型/思考参数，否则依次回退 `pi`、`~/.local/bin/pi`）。
2. 使用与计划卡绑定的 `--session-id <ID>` 与 `--mode json` 非交互调用 `pi`（`-p` 为布尔开关，**`@docs/exec-plans/active/<ID>.md` 必须作为独立参数**与提示词分开传递，避免 `pi` 将整串提示词误解析为文件路径）：
   ```bash
   pi --session-id <ID> --approve --exclude-tools ask_question --mode json -p @docs/exec-plans/active/<ID>.md "请先阅读 AGENTS.md、docs/generated/repo-index.json 与该执行计划卡：1) 严格按计划卡最小化实施代码与测试，保护前置脏文件，构建复用 repo-index.json 约定的单一 scratch 构建目录；2) 完成后执行基线/最终全量验证、格式化（仅触碰文件）、wk-opti 轻量检查与治理文档同步（跳过多轮内部 wk-review，深度代码审查统一交由阶段三跨模型执行；严禁 git commit / git add，勿提前将计划卡 status 改为 completed）；3) 输出改动清单、验证命令结果与残余风险。"
   ```
3. **进度感知与断点续跑**：
   - 主控为该后台任务设置合理的定期唤醒（默认 120–180 秒，可由 overrides 调整）；若到期仍在运行，解析任务日志 JSON 事件流中的最新工具调用并结合 `git status --short` 向用户做简短进度播报，不强行中断任务。
   - 若任务因超时或人工取消而中断，先核对 `~/.pi/agent/sessions/.../<ID>.jsonl` 与 `git status --short`，再使用同一 `--session-id <ID>` 续跑，避免重复前序调研。
   - 若 `pi` 非零退出、JSON 事件流末尾 `agent_settled` 出现 `aborted: true` / 最终助手消息 `stopReason` 为 `"error"`，或回报 `blocked`，立即中止并向用户汇报原始错误与当前 `git status --short`，不进入阶段三。

## 3. 阶段三：独立只读跨模型 Review 与收敛（最多 2 轮返工）
1. 在**独立只读上下文或只读 subagent**（由主控同级模型执行，严禁修改任何源码）中按 `.agents/skills/wk-review/SKILL.md` 执行跨模型二审：
   - 对照 `docs/exec-plans/active/<ID>.md` 检查计划完成度、越界改动、前置保护文件完整性与回滚风险；
   - 审查当前全部未提交改动（`git status --short`、`git diff`、`git diff --cached` 及未跟踪新增源码），并核对阶段二 `pi` 产出的构建、格式、门禁与 `wk-opti` 证据。
2. 按审查判定分流：
   - **`approve`**（`P0 = 0` 且无未解 P1）：由主控将计划卡 Frontmatter 推进为 `status: completed`（保持 `docs/exec-plans/**` 未提交状态），流程收口为 `ready-to-commit`，严禁再改源码或治理文件。
   - **`request-changes`**（存在未解 P0/P1）：将具体 `文件:行号 + 触发证据 + 最小修复建议` 清单传回同一 `pi` 会话（`pi --session-id <ID> --approve --exclude-tools ask_question --mode json -p "..."`）实施定点修复并重跑完整验证，随后在同一只读上下文发起增量复核（逐条核销上轮问题并只审增量 diff）。**最多返工 2 轮**。
   - **`blocked` 或 2 轮返工后仍有阻塞项**：立即中止，输出阻塞清单与最小人工决策建议。

## 4. 交付要求
- **通过（`ready-to-commit`）**：汇总计划卡路径、阶段二 `pi` 改动与验证结果、阶段三独立二审轮次与 `approve` 结论、治理文档复核结论及暂存区/前置脏文件分离提醒（如有），提示用户确认后调用 `wk-commit`。
- **阻塞（`blocked`）**：标明中止阶段、未解 P0/P1 清单或 `pi` 失败摘要，以及下一步人工决策项。
