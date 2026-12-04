---
name: wk-sync
description: Synchronize and verify this repository's unified wk governance docs, repo-index.json, and project-local wk skills. Use after structural, build, test, or workflow changes, or when wk warns about kit version drift. Do not use for source-code refactoring or unrelated feature work.
---

# wk-sync（治理同步与套件巡检）

本技能为 `wk-kit` 托管的项目级薄入口。请勿直接编辑本文件；项目特有规则请写入 `.agents/wk-overrides/wk-sync.md`。

## 1. 启动上下文
1. 读取 `AGENTS.md`、`docs/generated/repo-index.json` 及 `.agents/wk-overrides/wk-sync.md`（若存在）。
2. 遵循 `AGENTS.md` 中的 `governance-sync` 与 `plan-commit-approval` 门禁。

## 2. 执行步骤
1. 运行同步与巡检命令：
   ```bash
   wk sync "$PWD"
   ```
2. 核对六份受控治理文档是否与当前代码、构建命令、验证命令、模块边界一致：
   - `AGENTS.md`、`ARCHITECTURE.md`、`docs/VALIDATION.md`、`docs/TASK_RECIPES.md`、`docs/COMMENT_STYLE.md`、`docs/generated/repo-index.json`。
   - 有事实变更时仅更新受影响段落；无变化时不制造空改动，仅记录 `治理文档：已复核，无需更新`。
3. 若 `wk sync` 报告项目技能版本落后或托管文件缺失，先预览再按需升级：
   ```bash
   wk upgrade "$PWD" --dry-run
   ```
4. 若有需要验收的报告或 `docs/exec-plans/active/` 卡片，运行 `wk validate`。

## 3. 交付要求
- 汇报 `wk sync` 状态、受更新的治理文件（或明确记录 `治理文档：已复核，无需更新`）及剩余待处理项。
