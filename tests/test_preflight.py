#!/usr/bin/env python3
"""Tests for system tool preflight checks during `wk init`."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from wk_kit.preflight import parse_version, run_preflight_checks, version_meets_min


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


class PreflightUnitTest(unittest.TestCase):
    def test_parse_version_handles_common_tool_outputs(self) -> None:
        self.assertEqual(parse_version("Python 3.9.25"), (3, 9, 25))
        self.assertEqual(parse_version("git version 2.52.1"), (2, 52, 1))
        self.assertEqual(parse_version("GNU bash, version 5.1.8(1)-release"), (5, 1, 8))
        self.assertEqual(parse_version("Cppcheck 2.9"), (2, 9))
        self.assertEqual(parse_version("LLVM (http://llvm.org/):\n  LLVM version 23.1.6"), (23, 1, 6))
        self.assertEqual(parse_version("cmake version 3.31.8"), (3, 31, 8))
        self.assertIsNone(parse_version("no version here"))

    def test_version_meets_min(self) -> None:
        self.assertTrue(version_meets_min((3, 9, 25), (3, 8)))
        self.assertTrue(version_meets_min((2, 0), (2, 0, 0)))
        self.assertFalse(version_meets_min((3, 7, 12), (3, 8)))
        self.assertFalse(version_meets_min(None, (2, 0)))
        self.assertTrue(version_meets_min(None, None))

    def test_missing_required_tool_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            fake_which = lambda name: None if name == "git" else f"/usr/bin/{name}"
            fake_ver = lambda _p, name: {
                "python3": "Python 3.11.0",
                "bash": "GNU bash, version 5.1.8",
            }.get(name, "")
            report = run_preflight_checks(
                repo,
                ["wk-sync", "wk-commit", "wk-perf"],
                {"build_systems": []},
                which_fn=fake_which,
                version_probe_fn=fake_ver,
            )
            self.assertFalse(report["ok"])
            self.assertEqual(report["status"], "error")
            self.assertEqual(report["missing_required"], ["git"])

    def test_missing_recommended_cpp_tools_warns_or_fails_in_strict_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / ".clang-format").write_text("BasedOnStyle: Google\n", encoding="utf-8")
            fake_which = lambda name: None if name in {"cppcheck", "clang-format"} else f"/usr/bin/{name}"
            fake_ver = lambda _p, name: {
                "python3": "Python 3.11.0",
                "git": "git version 2.40.0",
                "bash": "GNU bash, version 5.1.8",
                "clang-tidy": "LLVM version 11.0.0",  # below 12.0
                "cmake": "cmake version 3.28.0",
            }.get(name, "")

            normal = run_preflight_checks(
                repo,
                ["wk-sync", "wk-audit-cpp"],
                {"build_systems": ["cmake"]},
                strict=False,
                which_fn=fake_which,
                version_probe_fn=fake_ver,
            )
            self.assertTrue(normal["ok"])
            self.assertEqual(normal["status"], "warn")
            self.assertEqual(sorted(normal["missing_recommended"]), ["clang-format", "cppcheck"])
            self.assertEqual(normal["outdated_recommended"], ["clang-tidy"])
            self.assertEqual(len(normal["warnings"]), 3)

            strict = run_preflight_checks(
                repo,
                ["wk-sync", "wk-audit-cpp"],
                {"build_systems": ["cmake"]},
                strict=True,
                which_fn=fake_which,
                version_probe_fn=fake_ver,
            )
            self.assertFalse(strict["ok"])
            self.assertEqual(strict["status"], "error")
            self.assertEqual(len(strict["errors"]), 3)

    def test_pi_flow_checks_recommended_pi_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            fake_ver = lambda _p, name: {
                "python3": "Python 3.11.0",
                "git": "git version 2.40.0",
                "bash": "GNU bash, version 5.1.8",
                "pi": "0.1.0",
            }.get(name, "")

            missing = run_preflight_checks(
                repo,
                ["wk-sync", "wk-pi-flow"],
                {"build_systems": []},
                strict=False,
                which_fn=lambda name: None if name == "pi" else f"/usr/bin/{name}",
                version_probe_fn=fake_ver,
            )
            self.assertTrue(missing["ok"])
            self.assertEqual(missing["status"], "warn")
            self.assertEqual(missing["missing_recommended"], ["pi"])

            present = run_preflight_checks(
                repo,
                ["wk-sync", "wk-pi-flow"],
                {"build_systems": []},
                strict=True,
                which_fn=lambda name: f"/usr/bin/{name}",
                version_probe_fn=fake_ver,
            )
            self.assertTrue(present["ok"])
            self.assertEqual(present["status"], "ok")

    def test_wk_init_includes_preflight_and_respects_skip_tool_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {"WK_REGISTRY_PATH": str(tmp_path / "projects.json")}
            repo = tmp_path / "demo_py"
            repo.mkdir()
            (repo / "app.py").write_text("print(1)\n", encoding="utf-8")

            p1 = run_wk(["init", str(repo), "--skip-bootstrap", "--dry-run"], env)
            self.assertEqual(p1.returncode, 0, msg=p1.stderr + p1.stdout)
            d1 = json.loads(p1.stdout)
            self.assertTrue(d1["preflight"]["ok"])
            checked_tools = {c["tool"] for c in d1["preflight"]["checks"]}
            self.assertEqual(checked_tools, {"python3", "git"})

            p2 = run_wk(["init", str(repo), "--skip-bootstrap", "--skip-tool-check", "--dry-run"], env)
            self.assertEqual(p2.returncode, 0, msg=p2.stderr + p2.stdout)
            d2 = json.loads(p2.stdout)
            self.assertEqual(d2["preflight"]["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
