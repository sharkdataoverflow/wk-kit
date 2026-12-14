#!/usr/bin/env python3
"""Tests for unified Document Envelope (YAML frontmatter, 6-section report, exec-plan cards)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent


def run_wk(args: list[str]) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "wk_kit.cli", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


VALID_UNIFIED_REPORT = """---
schema_version: 1
doc_type: perf-report
workflow: wk-perf
run_id: 20261204-083000-abc1234
repo_head: abc1234
scope: module-scope(src/decoder)
status: success
related_plan: docs/exec-plans/active/OPT-P0-001.md
artifacts:
  summary: docs/reports/perf/20261204-083000-abc1234/comparison.json
---

# 工作流报告：降低解码路径拷贝开销

## 1. 目标与范围

- 关联计划卡：OPT-P0-001

## 2. 环境与覆盖基线

- 构建模式：release，warmup=1，runs=5

## 3. 核心证据与结论

- 最终判定：success，median p99_ms 下降 12.0%

## 4. 变更与执行记录

- 仅修改 src/decoder/frame.cc，两级测试全部通过

## 5. 风险、限制与回滚

- 无回滚，护栏 rss_mb 变化 +0.3%

## 6. 复现命令与后续计划

```bash
wk perf bench --label after --cmd "make bench"
```
"""

VALID_PLAN_CARD = """---
schema_version: 1
doc_type: exec-plan
id: OPT-P0-001
title: 降低解码路径拷贝开销
kind: perf
priority: P0
scope: module-scope(src/decoder)
evidence_level: measured
status: success
rollback: 仅还原 src/decoder/frame.cc 本轮补丁
---

# OPT-P0-001

## 目标与阈值
- median p99_ms 下降 >= 8%
"""


class DocsContractTest(unittest.TestCase):
    def test_valid_report_plan_and_comparison_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            rep = p / "report.md"
            plan = p / "OPT-P0-001.md"
            comp = p / "comparison.json"
            rep.write_text(VALID_UNIFIED_REPORT, encoding="utf-8")
            plan.write_text(VALID_PLAN_CARD, encoding="utf-8")
            comp.write_text(json.dumps({"verdict": "success"}), encoding="utf-8")

            proc = run_wk(["validate", "--repo", str(p), "--report", str(rep), "--plan", str(plan), "--comparison", str(comp)])
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])

    def test_report_comparison_mismatch_and_vague_phrase_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            rep = p / "report.md"
            comp = p / "comparison.json"
            rep.write_text(VALID_UNIFIED_REPORT.replace("median p99_ms 下降 12.0%", "看起来有提升"), encoding="utf-8")
            comp.write_text(json.dumps({"verdict": "not-proven"}), encoding="utf-8")

            proc = run_wk(["validate", "--repo", str(p), "--report", str(rep), "--comparison", str(comp)])
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            joined = "\n".join(data["errors"])
            self.assertIn("看起来有提升", joined)
            self.assertIn("comparison.json verdict is 'not-proven'", joined)

    def test_perf_plan_in_progress_requires_measured_evidence(self) -> None:
        bad_plan = VALID_PLAN_CARD.replace("evidence_level: measured", "evidence_level: hypothesis").replace(
            "status: success", "status: in-progress"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            plan = p / "bad.md"
            plan.write_text(bad_plan, encoding="utf-8")
            proc = run_wk(["validate", "--repo", str(p), "--plan", str(plan)])
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertTrue(any("requires evidence_level='measured'" in e for e in data["errors"]))

    def test_feature_and_refactor_plan_kinds_pass_validation(self) -> None:
        for kind in ("feature", "refactor"):
            plan_text = (
                VALID_PLAN_CARD.replace("id: OPT-P0-001", f"id: {kind.upper()}-P1-001")
                .replace("kind: perf", f"kind: {kind}")
                .replace("evidence_level: measured", "evidence_level: hypothesis")
                .replace("status: success", "status: in-progress")
            )
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp)
                plan = p / f"{kind}.md"
                plan.write_text(plan_text, encoding="utf-8")
                proc = run_wk(["validate", "--repo", str(p), "--plan", str(plan)])
                self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
                data = json.loads(proc.stdout)
                self.assertTrue(data["ok"])

    def test_review_report_uses_canonical_statuses(self) -> None:
        review_report = (
            VALID_UNIFIED_REPORT.replace("doc_type: perf-report", "doc_type: review-report")
            .replace("workflow: wk-perf", "workflow: wk-review")
            .replace("status: success", "status: completed")
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            ok_rep = p / "review_ok.md"
            ok_rep.write_text(review_report, encoding="utf-8")
            proc_ok = run_wk(["validate", "--repo", str(p), "--report", str(ok_rep)])
            self.assertEqual(proc_ok.returncode, 0, msg=proc_ok.stdout + proc_ok.stderr)

            bad_rep = p / "review_bad.md"
            bad_rep.write_text(review_report.replace("status: completed", "status: approve"), encoding="utf-8")
            proc_bad = run_wk(["validate", "--repo", str(p), "--report", str(bad_rep)])
            self.assertEqual(proc_bad.returncode, 1)
            data = json.loads(proc_bad.stdout)
            self.assertTrue(any("Frontmatter status 'approve' invalid" in e for e in data["errors"]))

    def test_opti_and_ship_workflow_reports_pass_validation(self) -> None:
        for workflow in ("wk-opti", "wk-ship", "wk-pi-flow"):
            report = VALID_UNIFIED_REPORT.replace("workflow: wk-perf", f"workflow: {workflow}").replace(
                "status: success", "status: completed"
            )
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp)
                rep = p / f"{workflow}.md"
                rep.write_text(report, encoding="utf-8")
                proc = run_wk(["validate", "--repo", str(p), "--report", str(rep)])
                self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
                self.assertTrue(json.loads(proc.stdout)["ok"])

    def test_template_cli_and_thin_skill_frontmatter_consistency(self) -> None:
        for kind in ("report", "plan"):
            proc = run_wk(["template", kind])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(proc.stdout.startswith("---\n"))

        skills_dir = REPO_ROOT / "wk_kit" / "templates" / "skills"
        for skill_dir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
            text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertGreaterEqual(len(lines), 4, msg=f"{skill_dir.name}: missing frontmatter")
            self.assertEqual(lines[0], "---", msg=f"{skill_dir.name}: frontmatter must start with ---")
            end_idx = lines.index("---", 1)
            for line in lines[1:end_idx]:
                if ":" not in line:
                    continue
                _, raw_val = line.split(":", 1)
                val = raw_val.strip()
                is_quoted = (len(val) >= 2) and (
                    (val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")
                )
                if not is_quoted:
                    self.assertNotIn(
                        ": ",
                        val,
                        msg=f"{skill_dir.name}: unquoted YAML value contains ': ' -> {line}",
                    )
                    self.assertFalse(
                        val.endswith(":"),
                        msg=f"{skill_dir.name}: unquoted YAML value ends with ':' -> {line}",
                    )
            self.assertIn(f"name: {skill_dir.name}", text)
            self.assertIn(".agents/wk-overrides/", text)
            self.assertLessEqual(len(lines), 80)

    def test_wk_pi_flow_cli_invocation_contract(self) -> None:
        text = (REPO_ROOT / "wk_kit" / "templates" / "skills" / "wk-pi-flow" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        # @file must be a separate positional arg after -p, never merged into the quoted prompt string
        self.assertIn("--session-id <ID>", text)
        self.assertIn("--exclude-tools ask_question", text)
        self.assertIn("--mode json", text)
        self.assertIn('-p @docs/exec-plans/active/<ID>.md "', text)
        self.assertNotIn('-p "@docs/exec-plans/active/<ID>.md ', text)


if __name__ == "__main__":
    unittest.main()
