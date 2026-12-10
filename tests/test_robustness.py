"""Regression tests for P1 robustness fixes (WK-OPT-001 Stage 1)."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from wk_kit.cli import main as wk_main
from wk_kit.commands import audit_cmd
from wk_kit.config import atomic_write_json, load_registry, load_repo_index
from wk_kit.detect import detect_repo_traits
from wk_kit.engines.perf.run_bench import execute_once
from wk_kit.manifest import inspect_project_status, load_manifest

REPO_ROOT = Path(__file__).resolve().parents[1]


class RobustnessTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "POSIX process group cleanup test")
    def test_run_bench_timeout_kills_child_process_group(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pid_file = tmp_dir / "child.pid"
            # Spawn a background child process inside the shell and wait on it.
            cmd = f"{shlex.quote(sys.executable)} -c 'import time; time.sleep(30)' & echo $! > {shlex.quote(str(pid_file))}; wait"
            with self.assertRaises(subprocess.TimeoutExpired):
                execute_once(cmd, tmp_dir, timeout=0.35)

            self.assertTrue(pid_file.is_file(), "child process did not record its PID before timeout")
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())

            # Wait briefly for the killed child process to exit (reaped or zombie in PID-ns sandboxes).
            def _is_running(pid: int) -> bool:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return False
                stat_path = Path(f"/proc/{pid}/stat")
                if stat_path.is_file():
                    try:
                        stat_text = stat_path.read_text(encoding="utf-8")
                        rparen = stat_text.rfind(")")
                        if rparen != -1:
                            state = stat_text[rparen + 2 : rparen + 3]
                            if state in {"Z", "X"}:
                                return False
                    except OSError:
                        return False
                return True

            alive = True
            for _ in range(20):
                if not _is_running(child_pid):
                    alive = False
                    break
                time.sleep(0.05)
            self.assertFalse(alive, f"Orphaned child PID {child_pid} survived benchmark timeout")

    def test_detect_repo_traits_prunes_skipped_dirs_and_respects_depth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            # Populate a skipped directory with >400 C++ files that must be pruned.
            nm = repo / "node_modules" / "pkg"
            nm.mkdir(parents=True)
            for idx in range(420):
                (nm / f"ignored_{idx}.cpp").write_text("int x = 0;\n", encoding="utf-8")

            # Depth-4 C++ file must be ignored (len(rel.parts) == 4).
            deep = repo / "a" / "b" / "c"
            deep.mkdir(parents=True)
            (deep / "too_deep.cpp").write_text("int y = 0;\n", encoding="utf-8")

            # Shallow Python file must still be detected despite 420 files in node_modules.
            src = repo / "src"
            src.mkdir()
            (src / "app.py").write_text("print('hi')\n", encoding="utf-8")

            traits = detect_repo_traits(repo)
            self.assertFalse(traits["has_cpp"])
            self.assertEqual(traits["languages"], ["python"])

    def test_atomic_write_and_corrupted_state_files_raise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            target = repo / "state.json"
            atomic_write_json(target, {"ok": True})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})
            self.assertEqual(list(repo.glob(".*.tmp")), [])

            # Failed serialization must leave existing file intact and clean up temp file.
            with self.assertRaises(TypeError):
                atomic_write_json(target, {"bad": object()})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})
            self.assertEqual(list(repo.glob(".*.tmp")), [])

            # Corrupted manifest
            manifest_file = repo / ".agents" / "wk-manifest.json"
            manifest_file.parent.mkdir(parents=True)
            manifest_file.write_text("{broken json", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_manifest(repo)
            status = inspect_project_status(repo)
            self.assertEqual(status["status"], "corrupted-manifest")
            self.assertIn("error", status)

            # Corrupted repo-index.json
            index_file = repo / "docs" / "generated" / "repo-index.json"
            index_file.parent.mkdir(parents=True)
            index_file.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_repo_index(repo)

            # Corrupted registry
            reg_file = repo / "projects.json"
            reg_file.write_text("{not-json", encoding="utf-8")
            with mock.patch.dict(os.environ, {"WK_REGISTRY_PATH": str(reg_file)}):
                with self.assertRaises(ValueError):
                    load_registry()

    def test_audit_dry_run_quotes_spaces_and_baseline_uses_actual_run_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo with spaces"
            repo.mkdir()
            out_dir = base / "out dir"
            out_dir.mkdir()

            # Dry-run should emit shell-safe quoted arguments.
            dry_args = argparse.Namespace(
                root=str(repo),
                compile_db=str(base / "db dir" / "compile_commands.json"),
                output=str(out_dir),
                profile=None,
                exclude=None,
                changed_since=None,
                commit=None,
                skip_cppcheck=False,
                baseline=None,
                dry_run=True,
            )
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = audit_cmd.run_audit(dry_args)
            self.assertEqual(rc, 0)
            parsed = shlex.split(buf.getvalue().strip())
            self.assertIn(str(repo.resolve()), parsed)
            self.assertIn(str(out_dir.resolve()), parsed)

            # Pre-create a lexicographically larger directory to ensure audit_cmd does not pick it.
            decoy_dir = out_dir / "99999999-999999-decoy"
            decoy_dir.mkdir()
            (decoy_dir / "analyzer-findings.json").write_text('{"findings": []}\n', encoding="utf-8")

            actual_dir = out_dir / "20261210-000000-actual"
            actual_dir.mkdir()
            actual_findings = actual_dir / "analyzer-findings.json"
            actual_findings.write_text('{"schema_version": 1, "findings": []}\n', encoding="utf-8")
            baseline_file = base / "baseline.json"
            baseline_file.write_text('{"schema_version": 1, "entries": []}\n', encoding="utf-8")

            calls: list[list[str]] = []

            def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
                calls.append(cmd)
                if len(calls) == 1:
                    payload = json.dumps({"artifacts": {"analyzer_findings": str(actual_findings)}})
                    return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr="")
                # Simulate baseline comparison failure (returncode 2)
                return subprocess.CompletedProcess(cmd, 2, stdout="", stderr="baseline error")

            run_args = argparse.Namespace(
                root=str(repo),
                compile_db=str(base / "compile_commands.json"),
                output=str(out_dir),
                profile=None,
                exclude=None,
                changed_since=None,
                commit=None,
                skip_cppcheck=False,
                baseline=str(baseline_file),
                dry_run=False,
            )
            with mock.patch("wk_kit.commands.audit_cmd.subprocess.run", side_effect=fake_run):
                with mock.patch("sys.stdout", io.StringIO()):
                    rc = audit_cmd.run_audit(run_args)

            self.assertEqual(rc, 2)
            self.assertEqual(len(calls), 2)
            cmp_cmd = calls[1]
            self.assertIn(str(actual_findings), cmp_cmd)
            self.assertIn(str(actual_dir / "baseline-diff.json"), cmp_cmd)
            self.assertNotIn(str(decoy_dir / "analyzer-findings.json"), cmp_cmd)

    def test_status_and_upgrade_all_mark_stale_and_prune(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            reg_path = base / "projects.json"
            repo_a = base / "repo_a"
            repo_b = base / "repo_b"
            repo_a.mkdir()
            repo_b.mkdir()
            (repo_a / "a.py").write_text("x = 1\n", encoding="utf-8")
            (repo_b / "b.py").write_text("y = 2\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"WK_REGISTRY_PATH": str(reg_path)}):
                for repo in (repo_a, repo_b):
                    with mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                        rc = wk_main(["init", str(repo), "--skip-bootstrap", "--skip-tool-check"])
                    self.assertEqual(rc, 0)

                # Remove repo_b so its registry entry becomes stale.
                shutil.rmtree(repo_b)

                # --prune without --all must fail.
                with mock.patch("sys.stderr", io.StringIO()):
                    self.assertEqual(wk_main(["status", "--prune"]), 1)
                    self.assertEqual(wk_main(["upgrade", "--prune"]), 1)

                # status --all reports stale without modifying registry.
                out = io.StringIO()
                err = io.StringIO()
                with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
                    rc = wk_main(["status", "--all"])
                self.assertEqual(rc, 0)
                data = json.loads(out.getvalue())
                by_repo = {item["repo"]: item["status"] for item in data["projects"]}
                self.assertEqual(by_repo[str(repo_a.resolve())], "ok")
                self.assertEqual(by_repo[str(repo_b.resolve())], "stale")
                self.assertIn("--prune", err.getvalue())

                # upgrade --all --dry-run --prune previews removal without editing registry.
                out = io.StringIO()
                with mock.patch("sys.stdout", out):
                    rc = wk_main(["upgrade", "--all", "--dry-run", "--prune"])
                self.assertEqual(rc, 0)
                dry_data = json.loads(out.getvalue())
                self.assertEqual(dry_data["would_prune"], [str(repo_b.resolve())])
                self.assertIn(str(repo_b.resolve()), load_registry()["projects"])

                # status --all --prune cleans stale entry from registry.
                out = io.StringIO()
                with mock.patch("sys.stdout", out):
                    rc = wk_main(["status", "--all", "--prune"])
                self.assertEqual(rc, 0)
                pruned_data = json.loads(out.getvalue())
                self.assertEqual(pruned_data["pruned"], [str(repo_b.resolve())])
                self.assertEqual(pruned_data["count"], 1)
                self.assertNotIn(str(repo_b.resolve()), load_registry()["projects"])

    def test_audit_baseline_early_exit2_preserves_returncode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            out_dir = base / "out"
            baseline_file = base / "baseline.json"
            baseline_file.write_text('{"schema_version": 1, "entries": []}\n', encoding="utf-8")

            calls: list[list[str]] = []

            def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
                calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 2, stdout="", stderr="compile db missing\n")

            args = argparse.Namespace(
                root=str(repo),
                compile_db=str(base / "missing.json"),
                output=str(out_dir),
                profile=None,
                exclude=None,
                changed_since=None,
                commit=None,
                skip_cppcheck=False,
                baseline=str(baseline_file),
                dry_run=False,
            )
            err = io.StringIO()
            with mock.patch("wk_kit.commands.audit_cmd.subprocess.run", side_effect=fake_run):
                with mock.patch("sys.stderr", err):
                    rc = audit_cmd.run_audit(args)

            self.assertEqual(rc, 2)
            self.assertEqual(len(calls), 1)
            self.assertNotIn("failed to parse audit engine JSON", err.getvalue())

    def test_upgrade_all_isolates_corrupted_repo_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            reg_path = base / "projects.json"
            repo_a = base / "repo_a"
            repo_b = base / "repo_b"
            repo_a.mkdir()
            repo_b.mkdir()
            (repo_a / "a.py").write_text("x = 1\n", encoding="utf-8")
            (repo_b / "b.py").write_text("y = 2\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"WK_REGISTRY_PATH": str(reg_path)}):
                for repo in (repo_a, repo_b):
                    with mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                        self.assertEqual(wk_main(["init", str(repo), "--skip-bootstrap", "--skip-tool-check"]), 0)

                # Corrupt repo_a's repo-index.json; upgrade --all must isolate repo_a and still process repo_b.
                (repo_a / "docs" / "generated" / "repo-index.json").write_text("{broken", encoding="utf-8")
                out = io.StringIO()
                with mock.patch("sys.stdout", out):
                    rc = wk_main(["upgrade", "--all"])
                self.assertEqual(rc, 2)
                payload = json.loads(out.getvalue())
                by_repo = {item["repo"]: item for item in payload["results"]}
                self.assertFalse(by_repo[str(repo_a.resolve())]["ok"])
                self.assertEqual(by_repo[str(repo_a.resolve())]["status"], "corrupted-repo-index")
                self.assertTrue(by_repo[str(repo_b.resolve())]["ok"])

    def test_audit_engine_standalone_script_mode_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "cpp_repo"
            repo.mkdir()
            src = repo / "main.cc"
            src.write_text("int main() { return 0; }\n", encoding="utf-8")
            compile_db = base / "compile_commands.json"
            compile_db.write_text(
                json.dumps([{"directory": str(repo), "file": str(src), "arguments": ["c++", "-c", str(src)]}]),
                encoding="utf-8",
            )
            out_dir = base / "audit_out"
            script = REPO_ROOT / "wk_kit" / "engines" / "audit" / "run_static_analysis.py"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "--root",
                    str(repo),
                    "--compile-db",
                    str(compile_db),
                    "--output",
                    str(out_dir),
                    "--output-exact",
                    "--manifest-only",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["manifest"]["included_translation_units"], 1)


if __name__ == "__main__":
    unittest.main()
