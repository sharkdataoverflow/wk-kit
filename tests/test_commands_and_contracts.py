"""Unit tests for detect, sync, validate commands, and parse_frontmatter edge cases."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from wk_kit.cli import main as wk_main
from wk_kit.detect import detect_repo_traits
from wk_kit.docs_contract import parse_frontmatter


class DetectTraitsTest(unittest.TestCase):
    def test_detects_build_systems_languages_excludes_and_benchmarks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")
            (repo / "Makefile").write_text("all:\n", encoding="utf-8")
            (repo / "Cargo.toml").write_text("[package]\nname='x'\n", encoding="utf-8")
            (repo / "third_party").mkdir()
            (repo / "benchmarks").mkdir()
            (repo / "src").mkdir()
            (repo / "src" / "main.go").write_text("package main\n", encoding="utf-8")

            traits = detect_repo_traits(repo)
            self.assertTrue(traits["has_cpp"])
            self.assertTrue(traits["has_benchmarks"])
            self.assertEqual(traits["default_build_mode"], "release")
            self.assertIn("cmake", traits["build_systems"])
            self.assertIn("make", traits["build_systems"])
            self.assertIn("cargo", traits["build_systems"])
            self.assertIn("go", traits["languages"])
            self.assertIn("rust", traits["languages"])
            self.assertIn("third_party", traits["suggested_excludes"])
            self.assertIn("wk-audit-cpp", traits["recommended_skills"])

    def test_interpreted_repo_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "package.json").write_text("{}\n", encoding="utf-8")
            (repo / "perf_hotpath.js").write_text("console.log(1)\n", encoding="utf-8")
            traits = detect_repo_traits(repo)
            self.assertFalse(traits["has_cpp"])
            self.assertTrue(traits["has_benchmarks"])
            self.assertEqual(traits["default_build_mode"], "interpreted")
            self.assertNotIn("wk-audit-cpp", traits["recommended_skills"])


class SyncAndValidateCommandTest(unittest.TestCase):
    def test_sync_uninitialized_and_missing_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                rc = wk_main(["sync", str(repo)])
            self.assertEqual(rc, 1)
            payload = json.loads(out.getvalue())
            self.assertFalse(payload["ok"])
            self.assertIn("not wk-initialized", payload["error"])

            err = io.StringIO()
            with mock.patch("sys.stderr", err):
                rc_missing = wk_main(["sync", str(repo / "does-not-exist")])
            self.assertEqual(rc_missing, 1)

    def test_sync_skip_bootstrap_check_refreshes_repo_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "proj"
            repo.mkdir()
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            reg = base / "projects.json"
            with mock.patch.dict(os.environ, {"WK_REGISTRY_PATH": str(reg)}):
                with mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                    self.assertEqual(wk_main(["init", str(repo), "--skip-bootstrap", "--skip-tool-check"]), 0)

                out = io.StringIO()
                with mock.patch("sys.stdout", out):
                    rc = wk_main(["sync", str(repo), "--skip-bootstrap-check"])
                self.assertEqual(rc, 0)
                data = json.loads(out.getvalue())
                self.assertTrue(data["ok"])
                self.assertFalse(data["bootstrap_check"]["ran"])
                self.assertEqual(data["drift"]["status"], "ok")

    def test_validate_args_clean_repo_and_bad_comparison(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            # No validation target specified -> rc=1
            with mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(wk_main(["validate", "--repo", str(repo)]), 1)

            # Init git repo and verify clean vs dirty --expect-clean-repo
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)
            (repo / "README.md").write_text("hi\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                rc_clean = wk_main(["validate", "--repo", str(repo), "--expect-clean-repo"])
            self.assertEqual(rc_clean, 0)
            self.assertTrue(json.loads(out.getvalue())["ok"])

            (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                rc_dirty = wk_main(["validate", "--repo", str(repo), "--expect-clean-repo"])
            self.assertEqual(rc_dirty, 1)
            self.assertIn("not clean", json.loads(out.getvalue())["errors"][0])

            # Invalid comparison JSON is reported as error
            bad_comp = repo / "bad_comp.json"
            bad_comp.write_text("{broken", encoding="utf-8")
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                rc_comp = wk_main(
                    ["validate", "--repo", str(repo), "--expect-clean-repo", "--comparison", str(bad_comp)]
                )
            self.assertEqual(rc_comp, 1)
            errors = json.loads(out.getvalue())["errors"]
            self.assertTrue(any("Invalid comparison JSON" in e for e in errors))


class FrontmatterEdgeCasesTest(unittest.TestCase):
    def test_parse_frontmatter_edge_cases(self) -> None:
        # Missing or unclosed delimiter
        self.assertEqual(parse_frontmatter("# Just markdown\n"), (None, "# Just markdown\n"))
        self.assertEqual(parse_frontmatter("---\nkey: val\nno closing"), (None, "---\nkey: val\nno closing"))

        # Nested dict, list, comments, blank lines, quotes, and colons in values
        md = (
            "---\n"
            "# top comment\n"
            "schema_version: 1\n"
            "url: 'https://example.com:8080/a'\n"
            'title: "quoted: value"\n'
            "cmd: `pytest -q`\n"
            "\n"
            "artifacts:\n"
            "  report: docs/reports/r.md\n"
            "  # nested comment\n"
            "tags:\n"
            "  - alpha\n"
            "  - 'beta'\n"
            "---\n"
            "Body line\n"
        )
        fm, body = parse_frontmatter(md)
        self.assertIsNotNone(fm)
        assert fm is not None
        self.assertEqual(fm["schema_version"], "1")
        self.assertEqual(fm["url"], "https://example.com:8080/a")
        self.assertEqual(fm["title"], "quoted: value")
        self.assertEqual(fm["cmd"], "pytest -q")
        self.assertEqual(fm["artifacts"], {"report": "docs/reports/r.md"})
        self.assertEqual(fm["tags"], ["alpha", "beta"])
        self.assertEqual(body.strip(), "Body line")


if __name__ == "__main__":
    unittest.main()
