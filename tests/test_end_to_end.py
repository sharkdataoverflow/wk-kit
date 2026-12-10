#!/usr/bin/env python3
"""End-to-end integration test across init -> audit dry-run -> perf bench/compare -> validate -> sync."""

from __future__ import annotations

import contextlib
import io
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

            # 2b. wk audit incremental performance profile forwards --changed-since, --commit, --profile performance, --skip-cppcheck
            p_aud_perf = run_wk(
                [
                    "audit",
                    "--root",
                    str(repo),
                    "--changed-since",
                    "HEAD",
                    "--profile",
                    "performance",
                    "--skip-cppcheck",
                    "--dry-run",
                ],
                env,
            )
            self.assertEqual(p_aud_perf.returncode, 0, msg=p_aud_perf.stderr)
            self.assertIn("--changed-since HEAD", p_aud_perf.stdout)
            self.assertIn("--profile performance", p_aud_perf.stdout)
            self.assertIn("--skip-cppcheck", p_aud_perf.stdout)

            p_aud_commit = run_wk(
                [
                    "audit",
                    "--root",
                    str(repo),
                    "--commit",
                    "HEAD",
                    "--profile",
                    "performance",
                    "--skip-cppcheck",
                    "--dry-run",
                ],
                env,
            )
            self.assertEqual(p_aud_commit.returncode, 0, msg=p_aud_commit.stderr)
            self.assertIn("--commit HEAD", p_aud_commit.stdout)
            self.assertIn("--profile performance", p_aud_commit.stdout)
            self.assertIn("--skip-cppcheck", p_aud_commit.stdout)

            p_aud_both = run_wk(
                ["audit", "--root", str(repo), "--changed-since", "HEAD", "--commit", "HEAD", "--dry-run"],
                env,
            )
            self.assertEqual(p_aud_both.returncode, 1)
            self.assertIn("mutually exclusive", p_aud_both.stderr)

            from wk_kit.engines.audit.run_static_analysis import resolve_profiles

            prof_names, checks, extra_args = resolve_profiles("performance", None)
            self.assertEqual(prof_names, ["performance"])
            self.assertEqual(checks, "-*,performance-*")
            self.assertEqual(extra_args, [])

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

    def test_audit_commit_scope_excludes_dirty_worktree_and_handles_root_commit(self) -> None:
        from wk_kit.engines.audit import run_static_analysis as rsa

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "cpp_commits"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)

            # Root commit: a.cc + a.h
            a_cc = repo / "a.cc"
            a_h = repo / "a.h"
            b_cc = repo / "b.cc"
            a_cc.write_text("int a() { return 1; }\n", encoding="utf-8")
            a_h.write_text("int a();\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.cc", "a.h"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "root commit"], cwd=repo, check=True)
            root_sha = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
            ).stdout.strip()

            # Second commit: b.cc only
            b_cc.write_text("int b() { return 2; }\n", encoding="utf-8")
            subprocess.run(["git", "add", "b.cc"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "add b"], cwd=repo, check=True)
            second_sha = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
            ).stdout.strip()

            # Dirty worktree + untracked file must NOT leak into --commit scan
            a_cc.write_text("int a() { return 42; }\n", encoding="utf-8")
            (repo / "c.cc").write_text("int c() { return 3; }\n", encoding="utf-8")

            root_paths, root_headers = rsa.collect_commit_files(repo, root_sha)
            self.assertEqual(root_paths, {a_cc.resolve(), a_h.resolve()})
            self.assertEqual(root_headers, ["a.h"])

            second_paths, second_headers = rsa.collect_commit_files(repo, second_sha)
            self.assertEqual(second_paths, {b_cc.resolve()})
            self.assertEqual(second_headers, [])

            with self.assertRaises(ValueError):
                rsa.collect_commit_files(repo, "nonexistent_commit_sha")

            # Verify full manifest filtering via run_static_analysis --commit --manifest-only
            compile_db = tmp_path / "compile_commands.json"
            compile_db.write_text(
                json.dumps(
                    [
                        {"directory": str(repo), "file": str(a_cc), "arguments": ["c++", "-c", str(a_cc)]},
                        {"directory": str(repo), "file": str(b_cc), "arguments": ["c++", "-c", str(b_cc)]},
                    ]
                ),
                encoding="utf-8",
            )
            out_dir = tmp_path / "audit_out"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = rsa.main(
                    [
                        "--root",
                        str(repo),
                        "--compile-db",
                        str(compile_db),
                        "--output",
                        str(out_dir),
                        "--output-exact",
                        "--commit",
                        second_sha,
                        "--profile",
                        "performance",
                        "--skip-cppcheck",
                        "--manifest-only",
                    ]
                )
            self.assertEqual(rc, 0)
            manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["commit"], second_sha)
            self.assertTrue(manifest["focused_scan"])
            self.assertEqual(manifest["included"], [str(b_cc.resolve())])

    def test_audit_commit_edge_cases_merge_empty_injection_ambiguous_delete_header_and_unicode(self) -> None:
        import argparse
        from wk_kit.commands.audit_cmd import build_audit_command
        from wk_kit.engines.audit import run_static_analysis as rsa

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {"WK_REGISTRY_PATH": str(tmp_path / "projects.json")}
            repo = tmp_path / "cpp_edge"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)

            # Base commit with file 'foo' (will collide with tag 'foo') and space/unicode path
            foo_file = repo / "foo"
            foo_file.write_text("tag collision test\n", encoding="utf-8")
            unicode_cc = repo / "dir with space" / "测试 源码.cc"
            unicode_cc.parent.mkdir(parents=True, exist_ok=True)
            unicode_cc.write_text("int u() { return 0; }\n", encoding="utf-8")
            subprocess.run(["git", "add", "foo", "dir with space/测试 源码.cc"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True)
            subprocess.run(["git", "tag", "foo"], cwd=repo, check=True)

            # Tag colliding with filename + space/unicode path must resolve cleanly
            tag_paths, _ = rsa.collect_commit_files(repo, "foo")
            self.assertIn(foo_file.resolve(), tag_paths)
            self.assertIn(unicode_cc.resolve(), tag_paths)

            # Branch 'feat' adds f.cc while 'main' adds m.cc, then --no-ff merge
            subprocess.run(["git", "checkout", "-q", "-b", "feat"], cwd=repo, check=True)
            f_cc = repo / "f.cc"
            f_cc.write_text("int f() { return 1; }\n", encoding="utf-8")
            subprocess.run(["git", "add", "f.cc"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "feat add f"], cwd=repo, check=True)

            subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
            m_cc = repo / "m.cc"
            m_cc.write_text("int m() { return 2; }\n", encoding="utf-8")
            subprocess.run(["git", "add", "m.cc"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "main add m"], cwd=repo, check=True)

            subprocess.run(["git", "merge", "-q", "--no-ff", "feat", "-m", "merge feat"], cwd=repo, check=True)
            merge_sha = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
            ).stdout.strip()
            merge_paths, _ = rsa.collect_commit_files(repo, merge_sha)
            self.assertEqual(merge_paths, {f_cc.resolve()})

            # Header-only commit triggers header_only_changes_warning with rc=0
            only_h = repo / "only.h"
            only_h.write_text("int only();\n", encoding="utf-8")
            subprocess.run(["git", "add", "only.h"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "header only"], cwd=repo, check=True)
            header_sha = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
            ).stdout.strip()

            compile_db = tmp_path / "compile_commands.json"
            compile_db.write_text(
                json.dumps(
                    [
                        {"directory": str(repo), "file": str(f_cc), "arguments": ["c++", "-c", str(f_cc)]},
                        {"directory": str(repo), "file": str(m_cc), "arguments": ["c++", "-c", str(m_cc)]},
                    ]
                ),
                encoding="utf-8",
            )
            hdr_out = tmp_path / "hdr_out"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_hdr = rsa.main(
                    [
                        "--root",
                        str(repo),
                        "--compile-db",
                        str(compile_db),
                        "--output",
                        str(hdr_out),
                        "--output-exact",
                        "--commit",
                        header_sha,
                        "--skip-cppcheck",
                        "--manifest-only",
                    ]
                )
            self.assertEqual(rc_hdr, 0)
            hdr_manifest = json.loads((hdr_out / "manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(hdr_manifest["header_only_changes_warning"])
            self.assertEqual(hdr_manifest["included_translation_units"], 0)
            self.assertEqual(hdr_manifest["changed_headers"], ["only.h"])

            # Delete-only commit excludes deleted paths (--diff-filter=d)
            subprocess.run(["git", "rm", "-q", "m.cc", "only.h"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "delete files"], cwd=repo, check=True)
            del_sha = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
            ).stdout.strip()
            del_paths, del_headers = rsa.collect_commit_files(repo, del_sha)
            self.assertEqual(del_paths, set())
            self.assertEqual(del_headers, [])

            # Empty / whitespace / option-like revisions fail fast in both engine and CLI
            for bad_rev in ("", "   ", "--abbrev-ref=loose"):
                with self.assertRaises(ValueError):
                    rsa.collect_commit_files(repo, bad_rev)
                with self.assertRaises(ValueError):
                    rsa.collect_changed_files(repo, bad_rev)
                p_bad = run_wk(["audit", "--root", str(repo), f"--commit={bad_rev}", "--dry-run"], env)
                self.assertEqual(p_bad.returncode, 1, msg=p_bad.stderr + p_bad.stdout)

            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_empty = rsa.main(
                    [
                        "--root",
                        str(repo),
                        "--compile-db",
                        str(compile_db),
                        "--output",
                        str(tmp_path / "empty_out"),
                        "--output-exact",
                        "--commit",
                        "",
                        "--manifest-only",
                    ]
                )
            self.assertEqual(rc_empty, 2)

            p_empty_both = run_wk(
                ["audit", "--root", str(repo), "--changed-since", "HEAD", "--commit", "", "--dry-run"],
                env,
            )
            self.assertEqual(p_empty_both.returncode, 1)
            self.assertIn("mutually exclusive", p_empty_both.stderr)

            # build_audit_command handles legacy Namespace without new attrs and rejects mutually exclusive args
            legacy_ns = argparse.Namespace(
                root=str(repo),
                compile_db=None,
                output=None,
                profile=None,
                exclude=None,
                changed_since=None,
            )
            built_cmd, _, _ = build_audit_command(legacy_ns)
            self.assertNotIn("--commit", built_cmd)
            self.assertNotIn("--skip-cppcheck", built_cmd)

            conflict_ns = argparse.Namespace(
                root=str(repo),
                compile_db=None,
                output=None,
                profile=None,
                exclude=None,
                changed_since="HEAD",
                commit="HEAD",
                skip_cppcheck=False,
            )
            with self.assertRaises(ValueError):
                build_audit_command(conflict_ns)


if __name__ == "__main__":
    unittest.main()
