#!/usr/bin/env python3
"""Tests for wk init, status, and 3-state SHA-256 upgrade (copy and symlink modes)."""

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


def init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=path, check=True)


class InitAndUpgradeTest(unittest.TestCase):
    def test_init_copy_mode_cpp_vs_python_conditional_skills(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            reg_file = tmp_path / "projects.json"
            env = {"WK_REGISTRY_PATH": str(reg_file)}

            # C++ repo
            cpp_repo = tmp_path / "cpp_app"
            cpp_repo.mkdir()
            init_git_repo(cpp_repo)
            (cpp_repo / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")
            (cpp_repo / "third_party").mkdir()
            (cpp_repo / "main.cc").write_text("int main() { return 0; }\n", encoding="utf-8")

            p1 = run_wk(["init", str(cpp_repo)], env)
            self.assertEqual(p1.returncode, 0, msg=p1.stderr + p1.stdout)
            d1 = json.loads(p1.stdout)
            self.assertEqual(d1["enabled_skills"], ["wk-audit-cpp", "wk-commit", "wk-perf", "wk-sync"])
            self.assertTrue((cpp_repo / ".agents/skills/wk-audit-cpp/SKILL.md").is_file())
            self.assertTrue((cpp_repo / ".agents/skills/wk-commit/SKILL.md").is_file())
            self.assertTrue((cpp_repo / ".agents/wk-manifest.json").is_file())
            self.assertTrue((cpp_repo / ".agents/wk-overrides/README.md").is_file())
            self.assertTrue((cpp_repo / "docs/reports/audit").is_dir())
            self.assertTrue((cpp_repo / "docs/reports/perf").is_dir())

            # Pure Python repo should NOT install wk-audit-cpp
            py_repo = tmp_path / "py_app"
            py_repo.mkdir()
            init_git_repo(py_repo)
            (py_repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
            (py_repo / "app.py").write_text("print(1)\n", encoding="utf-8")

            p2 = run_wk(["init", str(py_repo), "--skip-bootstrap"], env)
            self.assertEqual(p2.returncode, 0, msg=p2.stderr + p2.stdout)
            d2 = json.loads(p2.stdout)
            self.assertEqual(d2["enabled_skills"], ["wk-commit", "wk-perf", "wk-sync"])
            self.assertFalse((py_repo / ".agents/skills/wk-audit-cpp").exists())
            idx = json.loads((py_repo / "docs/generated/repo-index.json").read_text(encoding="utf-8"))
            self.assertEqual(idx["wk"]["perf"]["default_build_mode"], "interpreted")

            # wk status --all sees both repos
            ps = run_wk(["status", "--all"], env)
            self.assertEqual(ps.returncode, 0, msg=ps.stderr)
            ds = json.loads(ps.stdout)
            self.assertEqual(ds["count"], 2)
            self.assertTrue(all(proj["status"] == "ok" for proj in ds["projects"]))

    def test_init_symlink_local_only_keeps_git_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {"WK_REGISTRY_PATH": str(tmp_path / "projects.json")}
            repo = tmp_path / "local_repo"
            repo.mkdir()
            init_git_repo(repo)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

            proc = run_wk(["init", str(repo), "--mode", "symlink", "--local-only", "--skip-bootstrap"], env)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            self.assertTrue((repo / ".agents/skills/wk-commit").is_symlink())
            self.assertTrue((repo / ".agents/skills/wk-perf").is_symlink())
            self.assertTrue((repo / ".agents/skills/wk-sync").is_symlink())

            exclude_text = (repo / ".git/info/exclude").read_text(encoding="utf-8")
            self.assertIn(".agents/skills/wk-perf", exclude_text)
            self.assertIn(".agents/wk-manifest.json", exclude_text)

            git_status = subprocess.run(
                ["git", "-C", str(repo), "status", "--porcelain"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self.assertNotIn(".agents/", git_status)

    def test_three_state_hash_upgrade_protects_local_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {"WK_REGISTRY_PATH": str(tmp_path / "projects.json")}
            repo = tmp_path / "upgrade_repo"
            repo.mkdir()
            init_git_repo(repo)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

            p_init = run_wk(["init", str(repo), "--skip-bootstrap"], env)
            self.assertEqual(p_init.returncode, 0, msg=p_init.stderr)

            perf_skill = repo / ".agents/skills/wk-perf/SKILL.md"
            sync_skill = repo / ".agents/skills/wk-sync/SKILL.md"
            manifest_file = repo / ".agents/wk-manifest.json"

            # 1) Simulate a clean outdated file (file matches manifest old hash, differs from latest template)
            sync_skill.write_text("# old managed version\n", encoding="utf-8")
            from wk_kit.manifest import sha256_file

            m_data = json.loads(manifest_file.read_text(encoding="utf-8"))
            m_data["kit_version"] = "0.0.1"
            m_data["files"][".agents/skills/wk-sync/SKILL.md"]["sha256"] = sha256_file(sync_skill)
            manifest_file.write_text(json.dumps(m_data, indent=2), encoding="utf-8")

            # 2) Simulate a locally modified file (file does NOT match manifest hash)
            perf_skill.write_text("# user local edit\n", encoding="utf-8")

            # Status reports locally-modified
            p_st = run_wk(["status", str(repo)], env)
            st = json.loads(p_st.stdout)
            self.assertEqual(st["status"], "locally-modified")
            states = {f["path"]: f["state"] for f in st["files"]}
            self.assertEqual(states[".agents/skills/wk-sync/SKILL.md"], "outdated")
            self.assertEqual(states[".agents/skills/wk-perf/SKILL.md"], "modified")

            # Upgrade without --force updates sync_skill cleanly, preserves perf_skill, exits 2
            p_up = run_wk(["upgrade", str(repo)], env)
            self.assertEqual(p_up.returncode, 2, msg=p_up.stdout)
            up = json.loads(p_up.stdout)
            self.assertEqual(len(up["conflicts"]), 1)
            self.assertIn("wk-perf/SKILL.md", up["conflicts"][0])
            self.assertIn("# wk-sync", sync_skill.read_text(encoding="utf-8"))
            self.assertEqual(perf_skill.read_text(encoding="utf-8"), "# user local edit\n")

            # Upgrade with --force overwrites perf_skill and exits 0
            p_force = run_wk(["upgrade", str(repo), "--force"], env)
            self.assertEqual(p_force.returncode, 0, msg=p_force.stdout)
            self.assertIn("# wk-perf", perf_skill.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
