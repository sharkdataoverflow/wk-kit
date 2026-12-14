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
            self.assertEqual(
                d1["enabled_skills"],
                ["wk-audit-cpp", "wk-commit", "wk-opti", "wk-perf", "wk-review", "wk-ship", "wk-sync"],
            )
            self.assertTrue((cpp_repo / ".agents/skills/wk-audit-cpp/SKILL.md").is_file())
            self.assertTrue((cpp_repo / ".agents/skills/wk-commit/SKILL.md").is_file())
            self.assertTrue((cpp_repo / ".agents/skills/wk-opti/SKILL.md").is_file())
            self.assertTrue((cpp_repo / ".agents/skills/wk-review/SKILL.md").is_file())
            self.assertTrue((cpp_repo / ".agents/skills/wk-ship/SKILL.md").is_file())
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
            self.assertEqual(
                d2["enabled_skills"],
                ["wk-commit", "wk-opti", "wk-perf", "wk-review", "wk-ship", "wk-sync"],
            )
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
            self.assertTrue((repo / ".agents/skills/wk-opti").is_symlink())
            self.assertTrue((repo / ".agents/skills/wk-perf").is_symlink())
            self.assertTrue((repo / ".agents/skills/wk-review").is_symlink())
            self.assertTrue((repo / ".agents/skills/wk-ship").is_symlink())
            self.assertTrue((repo / ".agents/skills/wk-sync").is_symlink())

            exclude_text = (repo / ".git/info/exclude").read_text(encoding="utf-8")
            self.assertIn(".agents/skills/wk-opti", exclude_text)
            self.assertIn(".agents/skills/wk-perf", exclude_text)
            self.assertIn(".agents/skills/wk-review", exclude_text)
            self.assertIn(".agents/skills/wk-ship", exclude_text)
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

    def test_upgrade_add_skills_enables_new_skill_and_rejects_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {"WK_REGISTRY_PATH": str(tmp_path / "projects.json")}
            repo = tmp_path / "legacy_repo"
            repo.mkdir()
            init_git_repo(repo)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

            p_init = run_wk(
                ["init", str(repo), "--skip-bootstrap", "--skills", "wk-sync,wk-commit,wk-perf"],
                env,
            )
            self.assertEqual(p_init.returncode, 0, msg=p_init.stderr + p_init.stdout)
            self.assertFalse((repo / ".agents/skills/wk-review").exists())
            manifest_before = (repo / ".agents/wk-manifest.json").read_text(encoding="utf-8")
            index_before = (repo / "docs/generated/repo-index.json").read_text(encoding="utf-8")

            # Empty, whitespace/comma-only, and unknown skills fail fast without mutating repo
            for bad_arg in ("", " , "):
                p_empty = run_wk(["upgrade", str(repo), "--add-skills", bad_arg], env)
                self.assertEqual(p_empty.returncode, 1)
                self.assertIn("requires at least one skill", p_empty.stderr)

            p_bad = run_wk(["upgrade", str(repo), "--add-skills", "wk-unknown,wk-unknown"], env)
            self.assertEqual(p_bad.returncode, 1)
            self.assertIn("['wk-unknown']", p_bad.stderr)
            self.assertEqual((repo / ".agents/wk-manifest.json").read_text(encoding="utf-8"), manifest_before)
            self.assertEqual((repo / "docs/generated/repo-index.json").read_text(encoding="utf-8"), index_before)

            # Dry-run previews addition without modifying disk
            p_dry = run_wk(["upgrade", str(repo), "--add-skills", "wk-review", "--dry-run"], env)
            self.assertEqual(p_dry.returncode, 0, msg=p_dry.stderr + p_dry.stdout)
            dry_res = json.loads(p_dry.stdout)
            self.assertEqual(dry_res["added_skills"], ["wk-review"])
            self.assertTrue(
                any(a["path"] == ".agents/skills/wk-review/SKILL.md" and a["action"] == "create" for a in dry_res["actions"])
            )
            self.assertFalse((repo / ".agents/skills/wk-review").exists())
            self.assertEqual((repo / ".agents/wk-manifest.json").read_text(encoding="utf-8"), manifest_before)
            self.assertEqual((repo / "docs/generated/repo-index.json").read_text(encoding="utf-8"), index_before)

            # Deduplicated valid --add-skills installs wk-review and updates manifest & repo-index.json
            p_add = run_wk(["upgrade", str(repo), "--add-skills", "wk-review,wk-review"], env)
            self.assertEqual(p_add.returncode, 0, msg=p_add.stderr + p_add.stdout)
            res = json.loads(p_add.stdout)
            self.assertEqual(res["added_skills"], ["wk-review"])
            self.assertTrue((repo / ".agents/skills/wk-review/SKILL.md").is_file())
            manifest = json.loads((repo / ".agents/wk-manifest.json").read_text(encoding="utf-8"))
            self.assertIn("wk-review", manifest["skills"])
            idx = json.loads((repo / "docs/generated/repo-index.json").read_text(encoding="utf-8"))
            self.assertIn("wk-review", idx["wk"]["enabled_skills"])

            # Re-running with an already enabled skill is idempotent
            p_again = run_wk(["upgrade", str(repo), "--add-skills", "wk-review"], env)
            self.assertEqual(p_again.returncode, 0, msg=p_again.stderr + p_again.stdout)
            self.assertEqual(json.loads(p_again.stdout)["added_skills"], [])

    def test_upgrade_add_skills_preserves_unmanaged_local_file_across_repeated_upgrades(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {"WK_REGISTRY_PATH": str(tmp_path / "projects.json")}
            repo = tmp_path / "conflict_repo"
            repo.mkdir()
            init_git_repo(repo)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

            p_init = run_wk(
                ["init", str(repo), "--skip-bootstrap", "--skills", "wk-sync,wk-commit,wk-perf"],
                env,
            )
            self.assertEqual(p_init.returncode, 0, msg=p_init.stderr + p_init.stdout)

            custom_review = repo / ".agents/skills/wk-review/SKILL.md"
            custom_review.parent.mkdir(parents=True, exist_ok=True)
            custom_review.write_text("# custom local wk-review\n", encoding="utf-8")

            # First --add-skills must report conflict and preserve local file
            p1 = run_wk(["upgrade", str(repo), "--add-skills", "wk-review"], env)
            self.assertEqual(p1.returncode, 2, msg=p1.stdout + p1.stderr)
            self.assertEqual(custom_review.read_text(encoding="utf-8"), "# custom local wk-review\n")

            # Status must still classify the unmanaged local file as modified (not outdated)
            p_st = run_wk(["status", str(repo)], env)
            st = json.loads(p_st.stdout)
            self.assertEqual(st["status"], "locally-modified")
            states = {f["path"]: f["state"] for f in st["files"]}
            self.assertEqual(states[".agents/skills/wk-review/SKILL.md"], "modified")

            # Subsequent upgrade without --force must still refuse to overwrite
            p2 = run_wk(["upgrade", str(repo)], env)
            self.assertEqual(p2.returncode, 2, msg=p2.stdout + p2.stderr)
            self.assertEqual(custom_review.read_text(encoding="utf-8"), "# custom local wk-review\n")

            # Explicit --force overwrites with managed template
            p3 = run_wk(["upgrade", str(repo), "--force"], env)
            self.assertEqual(p3.returncode, 0, msg=p3.stdout + p3.stderr)
            self.assertIn("# wk-review", custom_review.read_text(encoding="utf-8"))

    def test_upgrade_add_skills_symlink_local_only_updates_git_exclude(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {"WK_REGISTRY_PATH": str(tmp_path / "projects.json")}
            repo = tmp_path / "symlink_legacy_repo"
            repo.mkdir()
            init_git_repo(repo)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

            p_init = run_wk(
                [
                    "init",
                    str(repo),
                    "--mode",
                    "symlink",
                    "--local-only",
                    "--skip-bootstrap",
                    "--skills",
                    "wk-sync,wk-commit,wk-perf",
                ],
                env,
            )
            self.assertEqual(p_init.returncode, 0, msg=p_init.stderr + p_init.stdout)
            self.assertFalse((repo / ".agents/skills/wk-review").exists())

            p_add = run_wk(["upgrade", str(repo), "--add-skills", "wk-review"], env)
            self.assertEqual(p_add.returncode, 0, msg=p_add.stderr + p_add.stdout)
            self.assertTrue((repo / ".agents/skills/wk-review").is_symlink())

            exclude_text = (repo / ".git/info/exclude").read_text(encoding="utf-8")
            self.assertIn(".agents/skills/wk-review", exclude_text)

            git_status = subprocess.run(
                ["git", "-C", str(repo), "status", "--porcelain"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self.assertNotIn(".agents/", git_status)

    def test_upgrade_sync_recommended_per_repo_traits_dry_run_and_status_hints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {"WK_REGISTRY_PATH": str(tmp_path / "projects.json")}

            py_repo = tmp_path / "legacy_py"
            py_repo.mkdir()
            init_git_repo(py_repo)
            (py_repo / "app.py").write_text("x = 1\n", encoding="utf-8")

            cpp_repo = tmp_path / "legacy_cpp"
            cpp_repo.mkdir()
            init_git_repo(cpp_repo)
            (cpp_repo / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")
            (cpp_repo / "main.cc").write_text("int main() { return 0; }\n", encoding="utf-8")
            subprocess.run(["git", "add", "CMakeLists.txt", "main.cc"], cwd=cpp_repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=cpp_repo, check=True)

            # Initialize both with an older skill subset (missing wk-opti, wk-review, wk-ship; cpp also missing wk-audit-cpp)
            p_py = run_wk(["init", str(py_repo), "--skip-bootstrap", "--skills", "wk-sync,wk-commit,wk-perf"], env)
            self.assertEqual(p_py.returncode, 0, msg=p_py.stderr + p_py.stdout)

            p_cpp = run_wk(
                [
                    "init",
                    str(cpp_repo),
                    "--mode",
                    "symlink",
                    "--local-only",
                    "--skip-bootstrap",
                    "--skills",
                    "wk-sync,wk-commit,wk-perf",
                ],
                env,
            )
            self.assertEqual(p_cpp.returncode, 0, msg=p_cpp.stderr + p_cpp.stdout)

            # wk status reports ok + missing_recommended_skills and emits stderr hint
            p_st = run_wk(["status", str(py_repo)], env)
            self.assertEqual(p_st.returncode, 0, msg=p_st.stderr + p_st.stdout)
            st_py = json.loads(p_st.stdout)
            self.assertEqual(st_py["status"], "ok")
            self.assertEqual(st_py["missing_recommended_skills"], ["wk-opti", "wk-review", "wk-ship"])
            self.assertIn("--sync-recommended", p_st.stderr)

            # wk status --all hints batch sync
            p_st_all = run_wk(["status", "--all"], env)
            self.assertEqual(p_st_all.returncode, 0, msg=p_st_all.stderr + p_st_all.stdout)
            self.assertIn("wk upgrade --all --sync-recommended", p_st_all.stderr)

            # wk sync emits non-blocking warning about missing recommended skills
            p_sync = run_wk(["sync", str(py_repo), "--skip-bootstrap-check"], env)
            self.assertEqual(p_sync.returncode, 0, msg=p_sync.stderr + p_sync.stdout)
            sync_data = json.loads(p_sync.stdout)
            self.assertTrue(any("--sync-recommended" in w for w in sync_data["warnings"]))

            # Plain upgrade without --sync-recommended leaves skill set intact and hints on stderr
            p_plain = run_wk(["upgrade", str(py_repo)], env)
            self.assertEqual(p_plain.returncode, 0, msg=p_plain.stderr + p_plain.stdout)
            plain_res = json.loads(p_plain.stdout)
            self.assertEqual(plain_res["added_skills"], [])
            self.assertEqual(plain_res["missing_recommended_skills"], ["wk-opti", "wk-review", "wk-ship"])
            self.assertIn("--sync-recommended", p_plain.stderr)
            self.assertFalse((py_repo / ".agents/skills/wk-ship").exists())

            # --all --sync-recommended --dry-run previews per-repo recommended skills without mutating disk
            p_dry = run_wk(["upgrade", "--all", "--sync-recommended", "--dry-run"], env)
            self.assertEqual(p_dry.returncode, 0, msg=p_dry.stderr + p_dry.stdout)
            dry_by_repo = {item["repo"]: item for item in json.loads(p_dry.stdout)["results"]}
            self.assertEqual(
                dry_by_repo[str(py_repo.resolve())]["added_skills"],
                ["wk-opti", "wk-review", "wk-ship"],
            )
            self.assertEqual(
                dry_by_repo[str(cpp_repo.resolve())]["added_skills"],
                ["wk-audit-cpp", "wk-opti", "wk-review", "wk-ship"],
            )
            self.assertFalse((py_repo / ".agents/skills/wk-ship").exists())
            self.assertFalse((cpp_repo / ".agents/skills/wk-ship").exists())

            # --all --sync-recommended materializes skills according to each repo's traits
            p_all = run_wk(["upgrade", "--all", "--sync-recommended"], env)
            self.assertEqual(p_all.returncode, 0, msg=p_all.stderr + p_all.stdout)
            self.assertEqual(p_all.stderr, "")
            by_repo = {item["repo"]: item for item in json.loads(p_all.stdout)["results"]}
            self.assertEqual(by_repo[str(py_repo.resolve())]["missing_recommended_skills"], [])
            self.assertEqual(by_repo[str(cpp_repo.resolve())]["missing_recommended_skills"], [])

            self.assertTrue((py_repo / ".agents/skills/wk-ship/SKILL.md").is_file())
            self.assertFalse((py_repo / ".agents/skills/wk-audit-cpp").exists())
            self.assertTrue((cpp_repo / ".agents/skills/wk-ship").is_symlink())
            self.assertTrue((cpp_repo / ".agents/skills/wk-audit-cpp").is_symlink())

            exclude_text = (cpp_repo / ".git/info/exclude").read_text(encoding="utf-8")
            self.assertIn(".agents/skills/wk-ship", exclude_text)
            self.assertIn(".agents/skills/wk-audit-cpp", exclude_text)

            # Re-running --all --sync-recommended is idempotent
            p_again = run_wk(["upgrade", "--all", "--sync-recommended"], env)
            self.assertEqual(p_again.returncode, 0, msg=p_again.stderr + p_again.stdout)
            for item in json.loads(p_again.stdout)["results"]:
                self.assertEqual(item["added_skills"], [])
                self.assertEqual(item["missing_recommended_skills"], [])

            # Opt-in skill wk-pi-flow is not forced by --sync-recommended, and can be added via --add-skills
            self.assertFalse((py_repo / ".agents/skills/wk-pi-flow").exists())
            p_pi = run_wk(["upgrade", str(py_repo), "--add-skills", "wk-pi-flow"], env)
            self.assertEqual(p_pi.returncode, 0, msg=p_pi.stderr + p_pi.stdout)
            pi_res = json.loads(p_pi.stdout)
            self.assertEqual(pi_res["added_skills"], ["wk-pi-flow"])
            self.assertTrue((py_repo / ".agents/skills/wk-pi-flow/SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()
