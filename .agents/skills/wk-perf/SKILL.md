---
name: wk-perf
description: Run an evidence-driven performance optimization loop inside this wk-initialized repository using repo-index.json commands, docs/exec-plans/active/ task cards, statistical baseline/after comparison via wk perf, two-stage correctness checks, safe rollback, and unified docs/reports/perf/ reports. Do not use for read-only static quality audits (use wk-audit-cpp), lightweight diff/commit copy and over-abstraction checks (use wk-opti), or speculative refactoring.
---

# wk-perf（统一体系性能优化闭环）

本技能为 `wk-kit` 托管的项目级薄入口。请勿直接编辑本文件；项目特有规则请写入 `.agents/wk-overrides/wk-perf.md`。

**铁律**：没有 baseline 不得宣称成功；没有 `wk perf compare` 统计对比不得宣称成功；没有实测热点证据（`evidence_level: measured`）不得实施 `patch`。

## 1. 启动上下文
1. 读取 `AGENTS.md`、`docs/VALIDATION.md`、`docs/generated/repo-index.json`（重点 `wk.perf` 与 `wk.paths`）及 `.agents/wk-overrides/wk-perf.md`（若存在）。
2. 检查 `docs/exec-plans/active/` 中已有的 `kind: perf` 卡片（包括 `/wk-audit-cpp` 交接过来的性能线索）；无卡片时先确认范围（`entire-project` 或 `module-scope(<path>)`）并按 `wk template plan` 新建。

## 2. 执行步骤（`scan -> plan -> baseline -> diagnose -> patch -> validate -> [rollback ->] report`）
1. **锁定任务与基线**：选定单个 `kind: perf` 卡片（默认 `recommended-single-step` 等待确认），记录 `HEAD` 与脏文件清单，明确主指标、护栏指标与成功阈值。
2. **采集 Baseline**（优化构建，默认产物写入 `docs/reports/perf/<run-id>/`）：
   ```bash
   wk perf bench --repo "$PWD" --run-id <run-id> --label baseline \
     --cmd "<bench-cmd>" --metric "<name>:<lower|higher>:<source>" --runs 5 --warmup 1
   ```
3. **证据诊断**：结合 profiler/flamegraph/tracing 定位主导瓶颈，输出五段式诊断，将卡片 `evidence_level` 升级为 `measured`。
4. **最小补丁**：仅改主导瓶颈相关代码，保持外部语义不变，将新增 benchmark/test 资产与优化实验补丁严格隔离。
5. **两级验证 + 统计对比**：
   - 第一级快速冒烟测试（先跑 `smoke_test_cmd` 或目标单测，失败直接判 `failed` 并回滚）；
   - 运行同条件 `wk perf bench --label after`；
   - 运行统计对比：
     ```bash
     wk perf compare --repo "$PWD" --run-id <run-id> \
       --primary <metric> --threshold-pct 5.0
     ```
   - 仅当对比为 `success` 时运行全量功能测试（`full_test_cmd`）；任一失败降级为 `failed`。
6. **失败安全回滚**：`not-proven`、`regressed` 或 `failed` 立即精确回滚优化实验补丁（保留已确认的 benchmark/test 资产），禁止对脏工作区执行 `git reset --hard`。
7. **统一报告与验收**：按 `wk template report` 生成 `docs/reports/perf/<run-id>/report.md`，运行：
   ```bash
   wk validate --repo "$PWD" --report docs/reports/perf/<run-id>/report.md \
     --plan docs/exec-plans/active/<ID>.md \
     --comparison docs/reports/perf/<run-id>/comparison.json
   ```
   若最终 `success`，将卡片移至 `docs/exec-plans/completed/` 并按 `AGENTS.md` 执行治理复核（`wk sync`）。
