---
name: wk-audit-cpp
description: Run a read-only C/C++ quality, exception-safety, and concurrency audit inside this wk-initialized repository using repo-index.json configuration, unified docs/reports/audit/ outputs, and docs/exec-plans/active/ handoff cards. Do not use for live runtime/RPC debugging or implementing unapproved code edits.
---

# wk-audit-cpp（统一体系 C/C++ 只读质量审计）

本技能为 `wk-kit` 托管的项目级薄入口。请勿直接编辑本文件；项目特有规则请写入 `.agents/wk-overrides/wk-audit-cpp.md`。

## 1. 启动上下文
1. 读取 `AGENTS.md`、`docs/generated/repo-index.json`（重点 `wk.audit` 与 `wk.paths`）及 `.agents/wk-overrides/wk-audit-cpp.md`（若存在）。
2. 严守只读边界：不修改目标源码、不传 `--fix`、不污染 Git 工作区；编译目录与分析中间产物保持在 `wk.paths.scratch_root`。

## 2. 执行步骤
1. 确认或生成最新 `compile_commands.json`（优先复用 `repo-index.json` 中的 `wk.audit.compile_db`，C++ CMake 均在仓库外配置）。
2. 运行统一薄封装静态分析（自动注入 `repo-index.json` 里的 `compile_db`、`exclude_paths` 与 `default_profile`，产物落盘至 `docs/reports/audit/<run-id>/`）：
   ```bash
   wk audit --root "$PWD"
   ```
   按需附加 `--profile default,exception,concurrency`、`--changed-since <rev>` 或 `--baseline <path>`。
3. 先核对 `summary.json` 的 TU 覆盖率、工具版本、失败分类与缺失生成头文件，再按源码核实候选项（含异常契约、RAII、`noexcept`、并发与锁边界），区分确认缺陷、风险、技术债、误报与覆盖缺口。
4. 按 `wk` 统一报告信封（YAML Frontmatter + 6 段式结构，参考 `wk template report`）将审查报告写入 `docs/reports/audit/<run-id>/report.md`，核实结果写入同目录 `audit-findings.json`。
5. 对需落地修复的 P0/P1 缺陷或性能线索，按 `wk template plan` 在 `docs/exec-plans/active/` 生成统一计划卡（性能隐患标 `kind: perf`、`evidence_level: hypothesis`，供 `/wk-perf` 直接接手）。
6. 运行统一验收门禁：
   ```bash
   wk validate --repo "$PWD" --report docs/reports/audit/<run-id>/report.md
   ```

## 3. 交付要求
- 报告覆盖率统计、经源码核实的缺陷分级摘要、`report.md` 与 `audit-findings.json` 路径，以及新写入 `docs/exec-plans/active/` 的交接卡片列表。
