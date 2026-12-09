---
name: wk-review
description: Run a read-only, evidence-backed code review of working tree, staged, or branch/commit diffs inside this wk-initialized repository with P0/P1/P2 severity triage and bounded 2-3 round convergence. Use before wk-commit or on pull-request diffs; do not use to edit source code, run full-repo C++ static audits (use wk-audit-cpp), or commit changes (use wk-commit).
---

# wk-review（统一体系只读代码审查）

本技能为 `wk-kit` 托管的项目级薄入口。请勿直接编辑本文件；项目特有规则请写入 `.agents/wk-overrides/wk-review.md`。

## 1. 启动上下文与只读边界
1. 读取 `AGENTS.md`、`docs/generated/repo-index.json`（重点 `validation.commands`、`docs.comment_style`、`agent.commit_gate`）及 `.agents/wk-overrides/wk-review.md`（若存在）。
2. 严守只读边界：不修改业务源码、不执行 `git commit`、不改写 Git 历史。条件允许时，优先在独立只读上下文或 subagent 中审查 diff，避免原实现会话的思维惯性。

## 2. 审查步骤
1. **锁定范围（含未跟踪新增文件）**：
   - 默认审查未提交改动：结合 `git status --short`、`git diff` 与 `git diff --cached`，显式纳入未跟踪的新增源码文件；若用户指定 `<base>..HEAD` 或 commit，则审查对应范围。
   - 默认排除子模块、`docs/plans/**`、`docs/exec-plans/**`、`docs/reports/**`；对生成文件与 lockfile 仅检查元信息，跳过逐行审查。
2. **确定性证据前置**：
   - 先核对 `repo-index.json` 中记录的测试、构建、Lint 或静态分析结果；未运行或缺少覆盖的项明确记为“验证缺口”，不用肉眼替代编译器与测试。
3. **聚焦高价值维度审查**：
   - **正确性与边界**：逻辑缺陷、空值/越界、错误与异常路径、状态转换。
   - **回归与契约**：对外 API/CLI/配置 schema 变更、兼容性、新增分支测试覆盖。
   - **并发、资源与安全**：锁边界、资源释放与生命周期、注入/路径越界、敏感信息。
   - **治理门禁**：是否满足 `smallest-change`、`reuse-first`、`docs/COMMENT_STYLE.md` 与 `governance-sync`。
4. **分级与多轮收口规则**：
   - **P0（阻塞）**：明确 Bug、数据/安全风险、破坏契约或必现回归，必须修复。
   - **P1（重要风险）**：潜在边界缺陷、关键测试缺失或明显越界，建议修复或由用户明确接受残余风险。
   - **P2（轻微建议）**：可读性或风格改进，不阻塞且不触发复审。
   - 每条发现必须给出 `文件:行号`、触发场景/证据与最小修复建议，禁止空泛评价。
   - 普通改动最多 **2 轮**，高风险改动最多 **3 轮**。第 2 轮起须基于上轮问题清单逐条核销并只审查修复引入的增量 diff；无上轮基线时按第 1 轮处理。
   - 一旦 `P0 = 0`（且无未解决或未接受的 P1）即判定 `approve` 收口并交由 `wk-commit`；达到轮次上限仍有未解阻塞或分歧则判定 `blocked` 交由人工拍板。

## 3. 交付要求
- **默认轻量交付**：输出审查范围、最终判定（`approve | request-changes | blocked`）、P0/P1/P2 清单与验证缺口。
- **可选正式归档**（高风险或大变更）：按 `wk template report` 写入 `docs/reports/review/<run-id>/report.md`（Frontmatter 填 `doc_type: review-report`、`workflow: wk-review`、`status: completed | blocked`，正文 `## 3` 注明 `approve | request-changes | blocked`），运行 `wk validate --repo "$PWD" --report <path>`；延后处理的 P1/技术债按 `wk template plan` 写入 `docs/exec-plans/active/`。
