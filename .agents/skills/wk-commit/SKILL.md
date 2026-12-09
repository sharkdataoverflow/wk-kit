---
name: wk-commit
description: Commit code changes inside this wk-initialized repository with clean staging scope, staged diff code review, AGENTS.md governance-sync and zh-commit gates, repository-consistent message style, and clear post-commit reporting. Do not use for unrelated refactoring or rewriting history without explicit approval.
---

# wk-commit（统一体系安全提交工作流）

本技能为 `wk-kit` 托管的项目级薄入口。请勿直接编辑本文件；项目特有规则请写入 `.agents/wk-overrides/wk-commit.md`。

## 1. 启动上下文
1. 读取 `AGENTS.md`（重点 `smallest-change`、`zh-commit`、`governance-sync`、`plan-commit-approval` 门禁）、`docs/generated/repo-index.json` 及 `.agents/wk-overrides/wk-commit.md`（若存在）。

## 2. 执行步骤
1. **确认暂存范围**：
   - 运行 `git status --short` 与 `git diff --stat`，仅暂存本次需求相关文件。
   - 除非明确要求，否则排除子模块（不暂存子模块指针变更，也不审查子模块 diff）。
   - 排除临时产物（构建目录、benchmark 日志、临时文件）及 `docs/plans/**`、`docs/exec-plans/**`、`docs/reports/**`（除非用户明确批准提交）。
2. **安全红线**：
   - 禁止回退无关的用户修改；未经明确授权，禁止 `amend` / `rebase` / 改写历史或执行破坏性 Git 操作。
3. **治理复核与提交风格**：
   - 遵循 `governance-sync`：复核 6 份受控治理文档，有事实变更则一并更新，无变更则在提交正文记录 `治理文档：已复核，无需更新`。
   - 查看最近提交（`git log --oneline -n 10~20`）对齐仓库的 type 词汇、分隔符与语言习惯；同时遵守 `AGENTS.md` 的 `zh-commit` 规则（Conventional Commit 前缀可用英文，描述与正文使用中文；无明确风格时回退至 Conventional Commits）。
4. **提交前审查暂存代码**：
   - 若当前暂存改动已通过 `wk-review` 收口且此后无实质代码变更，仅核对暂存范围、误暂存文件与治理门禁，不重复做深度代码评审。
   - 否则使用 `git diff --cached` 完整审查暂存内容（默认忽略子模块），以 Code Reviewer 视角重点排查：逻辑 Bug、行为回归、误暂存文件、不安全的配置/资源变更、高风险改动缺少验证。
   - 发现阻塞项立即中止提交，按文件与行号报告问题及待补验证；仅在审查无阻塞项或用户明确接受残余风险后继续。
5. **提交前终检**：
   - 再次运行 `git diff --cached --stat` 确认无误暂存文件，确认提交信息与改动范围、仓库风格一致。
6. **执行提交并汇报**：
   - 创建提交后汇报：commit hash、完整提交信息、已提交文件摘要、剩余未暂存/未跟踪文件，以及被忽略的子模块变更（如有）。
