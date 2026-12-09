---
name: wk-opti
description: Run a lightweight performance, unnecessary-copy, and over-abstraction check on current working-tree/staged changes, a single git commit, or a branch diff inside this wk-initialized repository using incremental static checks, source-level analysis, and optional base-vs-after benchmarks. Do not use for full-project/module optimization programs (use wk-perf) or general correctness/commit review (use wk-review/wk-commit).
---

# wk-opti（单次改动 / 单 Commit 轻量性能优化与反过度封装）

本技能为 `wk-kit` 托管的项目级薄入口。请勿直接编辑本文件；项目特有规则请写入 `.agents/wk-overrides/wk-opti.md`。

**边界**：默认只做只读诊断与精简建议，不强制建 `docs/exec-plans/active/` 卡片或 6 段正式报告；未经用户确认不直接改源码；禁止对脏工作区执行 `git reset --hard`；无实测 benchmark 对比不得宣称“已实测提速”。

## 1. 启动上下文与范围锁定
1. 读取 `AGENTS.md`、`docs/generated/repo-index.json`（重点 `wk.perf`、`wk.audit`、`wk.paths`、`wk.detected`）及 `.agents/wk-overrides/wk-opti.md`（若存在）。
2. 按目标锁定唯一审查范围（排除子模块、生成文件、lockfile 及 `docs/plans/**`、`docs/exec-plans/**`、`docs/reports/**`）：
   - **当前未提交改动（默认）**：`git status --short`、`git diff`、`git diff --cached` 与未跟踪新增源码文件；
   - **单个 Commit（`<commit>`）**：使用 `git show --stat <commit>` 与 `git show <commit>` 精确审查该提交引入的改动（不混入当前脏工作区）；
   - **分支范围（`<base>..HEAD`）**：使用 `git diff <base>...HEAD`。

## 2. 执行步骤
1. **增量确定性扫描（C/C++ 优先）**：
   - 若仓库含 C/C++ 且存在有效 `compile_commands.json`（优先复用 `wk.audit.compile_db`），按目标运行增量性能静态检查：
     ```bash
     # 当前改动（或分支范围将 HEAD 替换为 <base>）：
     wk audit --root "$PWD" --changed-since HEAD --profile performance --skip-cppcheck
     # 单个 commit（精确只扫该 commit 改动的文件，不混入脏工作区）：
     wk audit --root "$PWD" --commit <commit> --profile performance --skip-cppcheck
     ```
     （若无编译库、缺少 `clang-tidy`、无匹配编译单元或非 C/C++ 仓库，记录为静态扫描缺口并继续；扫描历史 commit 时注意静态分析作用于当前工作树磁盘文件，若该文件后续改动较大须以 `git show <commit>` 为准）。
2. **源码级性能与反过度封装诊断**（仅聚焦目标改动引入的问题，不扩散重构存量无关代码）：
   - **多余拷贝与分配**：只读容器/字符串值传递、跨层无意义 DTO 转换、热路径隐式构造 `std::string`（可否用 `std::string_view` / `std::span` / `const T&`）、循环内重复构造或漏 `reserve`、对 `const` 对象 `std::move`、移动构造漏 `noexcept`、无必要 `std::shared_ptr` 原子计数。
   - **过度封装与抽象开销**：单一实现/单一调用方的新增虚基类、工厂、一次性透传 Wrapper、`std::function` 间接调用。
   - **算法与并发/IO 隐患**：循环内重复查表或 $O(N^2)$、不合理容器选型、锁粒度过大或锁内耗时操作、热路径刷盘/日志格式化。
   - 按 **P0（明确退化/热路径高开销）**、**P1（值得精简的拷贝或过度封装）**、**P2（微优化，不阻塞）** 分级，每条给出 `文件:行号`、开销证据与最小精简方案。
3. **可选 Benchmark 回归/收益对照（仅当仓库存在对应 bench 时）**：
   - 若 `wk.perf.bench_cmds` 或仓库已有覆盖目标改动的 benchmark：在 `wk.paths.scratch_root` 下创建只读临时 `git worktree` 对基线修订（当前改动取 `HEAD`、单 commit 取 `<commit>~1`）采集 `baseline`（显式 `--output` 写入主仓库 `docs/reports/perf/<run-id>/baseline.json`，避免清理 worktree 时丢失），对目标版本采集 `after`（若目标为非 `HEAD` 或脏工作区下的历史单 commit，`after` 同样在指向 `<commit>` 的临时 worktree 中采集并显式 `--output`），复用 `wk perf bench` 与 `wk perf compare` 判断有无退化或量化收益，结束后移除临时 worktree。
   - 若无对应 benchmark，明确标注“静态/源码级分析，无实测数据”。
4. **按确认精简与验证**：
   - 仅在用户确认后实施最小精简补丁，并运行受影响单测/冒烟测试（若跑过 bench，同步重跑 `after` + `compare`）。

## 3. 交付要求
- **默认轻量交付**：输出审查目标与范围、增量静态扫描摘要、P0/P1/P2 清单、bench 对照结果（或无 bench 说明）及建议精简动作。
- **可选升级与归档**：若发现需跨模块大改造的瓶颈，按 `wk template plan` 写入 `docs/exec-plans/active/`（`kind: perf`、`evidence_level: hypothesis`）交由 `/wk-perf`；仅当用户要求正式落盘时，按 `wk template report`（`doc_type: perf-report`、`workflow: wk-opti`）写入 `docs/reports/perf/<run-id>/report.md` 并运行 `wk validate --repo "$PWD" --report docs/reports/perf/<run-id>/report.md`（若跑过 bench 则附带 `--comparison`）。
