#!/usr/bin/env python3
"""End-to-end integration test across init -> audit dry-run -> perf bench/compare -> validate -> sync."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent


def run_wk(args: list[str], env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "wk_kit.cli", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


class EndToEndWorkflowTest(unittest.TestCase):
    def test_builtin_engines_and_templates_are_self_contained(self) -> None:
        from wk_kit.config import BOOTSTRAP_TEMPLATES_ROOT, ENGINES_ROOT, resolve_engine_script

        required_scripts = [
            ("bootstrap", "init_project_bootstrap.sh"),
            ("bootstrap", "check_bootstrap.py"),
            ("audit", "run_static_analysis.py"),
            ("audit", "compare_baseline.py"),
            ("perf", "run_bench.py"),
            ("perf", "compare_perf.py"),
        ]
        for engine, script_name in required_scripts:
            resolved = resolve_engine_script(engine, script_name)
            self.assertTrue(resolved.is_file(), msg=f"Missing engine script: {resolved}")
            self.assertTrue(str(resolved).startswith(str(ENGINES_ROOT.resolve())))

        for manifest_name in ("files.manifest", "dirs.manifest", "gitignore.manifest"):
            self.assertTrue((BOOTSTRAP_TEMPLATES_ROOT / manifest_name).is_file())

    def test_full_unified_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {"WK_REGISTRY_PATH": str(tmp_path / "projects.json")}
            repo = tmp_path / "sample_cpp_py"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)

            (repo / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")
            (repo / "third_party").mkdir()
            (repo / "bench.py").write_text(
                "import os; print(f\"LATENCY_MS={os.environ.get('FAKE_MS', '100.0')}\")\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "CMakeLists.txt", "bench.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

            # 1. wk init
            p_init = run_wk(["init", str(repo), "--local-only"], env)
            self.assertEqual(p_init.returncode, 0, msg=p_init.stderr + p_init.stdout)

            # 2. wk audit --dry-run picks up excludes & reports dir from repo-index.json
            p_aud = run_wk(["audit", "--root", str(repo), "--dry-run"], env)
            self.assertEqual(p_aud.returncode, 0, msg=p_aud.stderr)
            self.assertIn("--exclude third_party", p_aud.stdout)
            self.assertIn("docs/reports/audit", p_aud.stdout)

            # 3. wk perf bench (baseline & after) + compare
            run_id = "20261204-e2e"
            p_b = run_wk(
                [
                    "perf",
                    "bench",
                    "--repo",
                    str(repo),
                    "--run-id",
                    run_id,
                    "--label",
                    "baseline",
                    "--cmd",
                    f"{sys.executable} bench.py",
                    "--metric",
                    "latency_ms:lower:regex:LATENCY_MS=([0-9.]+)",
                    "--warmup",
                    "0",
                    "--runs",
                    "4",
                ],
                {**env, "FAKE_MS": "100.0"},
            )
            self.assertEqual(p_b.returncode, 0, msg=p_b.stderr + p_b.stdout)

            p_a = run_wk(
                [
                    "perf",
                    "bench",
                    "--repo",
                    str(repo),
                    "--run-id",
                    run_id,
                    "--label",
                    "after",
                    "--cmd",
                    f"{sys.executable} bench.py",
                    "--metric",
                    "latency_ms:lower:regex:LATENCY_MS=([0-9.]+)",
                    "--warmup",
                    "0",
                    "--runs",
                    "4",
                ],
                {**env, "FAKE_MS": "80.0"},
            )
            self.assertEqual(p_a.returncode, 0, msg=p_a.stderr + p_a.stdout)

            p_cmp = run_wk(
                [
                    "perf",
                    "compare",
                    "--repo",
                    str(repo),
                    "--run-id",
                    run_id,
                    "--primary",
                    "latency_ms",
                    "--threshold-pct",
                    "5.0",
                ],
                env,
            )
            self.assertEqual(p_cmp.returncode, 0, msg=p_cmp.stderr + p_cmp.stdout)
            comp_file = repo / "docs/reports/perf" / run_id / "comparison.json"
            self.assertTrue(comp_file.is_file())
            self.assertEqual(json.loads(comp_file.read_text(encoding="utf-8"))["verdict"], "success")

            # 4. Write unified report + plan card and run wk validate
            plan_file = repo / "docs/exec-plans/active/OPT-P0-001.md"
            plan_file.write_text(
                """---
schema_version: 1
doc_type: exec-plan
id: OPT-P0-001
title: 降低主路径延迟
kind: perf
priority: P0
scope: entire-project
evidence_level: measured
status: success
rollback: 回退单文件补丁
---

# OPT-P0-001
- 已实测降低 20%
""",
                encoding="utf-8",
            )
            report_file = repo / "docs/reports/perf" / run_id / "report.md"
            report_file.write_text(
                f"""---
schema_version: 1
doc_type: perf-report
workflow: wk-perf
run_id: {run_id}
repo_head: head123
scope: entire-project
status: success
related_plan: docs/exec-plans/active/OPT-P0-001.md
artifacts:
  summary: docs/reports/perf/{run_id}/comparison.json
---

# 工作流报告：降低主路径延迟

## 1. 目标与范围
- 范围：entire-project

## 2. 环境与覆盖基线
- release，4 轮样本

## 3. 核心证据与结论
- median 100ms -> 80ms (+20%)

## 4. 变更与执行记录
- 两级功能测试通过

## 5. 风险、限制与回滚
- 无回滚

## 6. 复现命令与后续计划
```bash
wk perf compare --run-id {run_id} --primary latency_ms
```
""",
                encoding="utf-8",
            )

            p_val = run_wk(
                [
                    "validate",
                    "--repo",
                    str(repo),
                    "--report",
                    str(report_file),
                    "--plan",
                    str(plan_file),
                    "--comparison",
                    str(comp_file),
                ],
                env,
            )
            self.assertEqual(p_val.returncode, 0, msg=p_val.stdout + p_val.stderr)
            self.assertTrue(json.loads(p_val.stdout)["ok"])

            # 5. wk sync runs built-in bootstrap checker and reports clean drift status
            p_sync = run_wk(["sync", str(repo)], env)
            self.assertEqual(p_sync.returncode, 0, msg=p_sync.stderr + p_sync.stdout)
            sync_data = json.loads(p_sync.stdout)
            self.assertEqual(sync_data["drift"]["status"], "ok")
            self.assertTrue(sync_data["bootstrap_check"]["ran"])


if __name__ == "__main__":
    unittest.main()
