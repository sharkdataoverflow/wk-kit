"""`wk init` command: bootstrap governance skeleton, detect repo traits, and install project-local wk skills."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

from wk_kit.config import (
    ALL_PROJECT_SKILLS,
    register_project,
    resolve_engine_script,
    upsert_repo_index_wk,
)
from wk_kit.detect import detect_repo_traits
from wk_kit.manifest import install_or_upgrade_skills
from wk_kit.preflight import run_preflight_checks


def register_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "init",
        help="Initialize a repository with unified wk governance docs and project-local .agents/skills/wk-* commands.",
    )
    parser.add_argument("target", nargs="?", default=".", help="Target repository root (default: current directory).")
    parser.add_argument(
        "--mode",
        choices=("copy", "symlink"),
        default="copy",
        help="Install mode: 'copy' (hash-managed thin shells, default) or 'symlink' (auto-updating local links).",
    )
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="Add installed .agents/skills/wk-* and manifest to .git/info/exclude so git status stays clean.",
    )
    parser.add_argument(
        "--skills",
        default=None,
        help=f"Comma-separated skills to install (default: auto-detected from repo traits; choices: {','.join(ALL_PROJECT_SKILLS)}).",
    )
    parser.add_argument(
        "--skip-bootstrap",
        action="store_true",
        help="Skip invoking the built-in governance bootstrap scaffold (only install wk skills & repo-index wk block).",
    )
    parser.add_argument(
        "--skip-tool-check",
        action="store_true",
        help="Skip system tool preflight checks (python3, git, bash, cppcheck, clang-tidy, etc.).",
    )
    parser.add_argument(
        "--strict-tools",
        action="store_true",
        help="Fail init if any recommended system tool is missing or below the minimum version.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview planned actions without modifying files.")
    parser.add_argument("--force", action="store_true", help="Overwrite locally modified or conflicting skill entries.")
    parser.set_defaults(handler=run_init)


def _run_bootstrap_scaffold(repo_root: Path, dry_run: bool) -> dict[str, Any]:
    script = resolve_engine_script("bootstrap", "init_project_bootstrap.sh")
    if not script.is_file():
        return {"ran": False, "reason": f"bootstrap engine script not found: {script}"}
    cmd = ["bash", str(script)]
    if dry_run:
        cmd.append("--dry-run")
    cmd.append(str(repo_root))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ran": True,
            "script": str(script),
            "returncode": 1,
            "stdout": [],
            "stderr": f"bootstrap scaffold failed: {exc}",
        }
    return {
        "ran": True,
        "script": str(script),
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip().splitlines()[:30],
        "stderr": proc.stderr.strip(),
    }


def _ensure_local_dirs(repo_root: Path) -> None:
    for rel in (
        "docs/plans",
        "docs/exec-plans/active",
        "docs/exec-plans/completed",
        "docs/reports/bootstrap",
        "docs/reports/audit",
        "docs/reports/perf",
    ):
        (repo_root / rel).mkdir(parents=True, exist_ok=True)


def run_init(args: argparse.Namespace) -> int:
    repo_root = Path(args.target).resolve()
    if not repo_root.is_dir():
        print(f"Error: target directory does not exist: {repo_root}", file=sys.stderr)
        return 1

    traits = detect_repo_traits(repo_root)
    if args.skills:
        skills = [s.strip() for s in args.skills.split(",") if s.strip()]
        invalid = [s for s in skills if s not in ALL_PROJECT_SKILLS]
        if invalid:
            print(
                f"Error: unknown skills {invalid}. Allowed: {', '.join(ALL_PROJECT_SKILLS)}.",
                file=sys.stderr,
            )
            return 1
    else:
        skills = traits["recommended_skills"]

    if args.skip_tool_check:
        preflight: dict[str, Any] = {
            "ok": True,
            "status": "skipped",
            "strict": args.strict_tools,
            "checks": [],
            "missing_required": [],
            "outdated_required": [],
            "missing_recommended": [],
            "outdated_recommended": [],
            "errors": [],
            "warnings": [],
        }
    else:
        preflight = run_preflight_checks(
            repo_root,
            skills,
            traits,
            skip_bootstrap=args.skip_bootstrap,
            strict=args.strict_tools,
        )
        for warn in preflight["warnings"]:
            print(f"Warning: {warn}", file=sys.stderr)
        if not preflight["ok"]:
            for err in preflight["errors"]:
                print(f"Error: {err}", file=sys.stderr)
            summary = {
                "repo": str(repo_root),
                "dry_run": args.dry_run,
                "aborted": True,
                "detected_traits": traits,
                "enabled_skills": skills,
                "preflight": preflight,
            }
            print(json.dumps(summary, indent=2, ensure_ascii=False))
            return 1

    bootstrap_info: dict[str, Any] = {"ran": False, "reason": "skipped by --skip-bootstrap"}
    if not args.skip_bootstrap:
        bootstrap_info = _run_bootstrap_scaffold(repo_root, dry_run=args.dry_run)

    install_result = install_or_upgrade_skills(
        repo_root,
        skills,
        mode=args.mode,
        local_only=args.local_only,
        dry_run=args.dry_run,
        force=args.force,
    )

    repo_index_written = None
    if not args.dry_run:
        _ensure_local_dirs(repo_root)
        repo_index_written = str(
            upsert_repo_index_wk(
                repo_root,
                mode=args.mode,
                local_only=args.local_only,
                enabled_skills=skills,
                traits=traits,
            )
        )
        register_project(repo_root, mode=args.mode, skills=skills, local_only=args.local_only)

    summary = {
        "repo": str(repo_root),
        "dry_run": args.dry_run,
        "mode": args.mode,
        "local_only": args.local_only,
        "detected_traits": traits,
        "enabled_skills": skills,
        "preflight": preflight,
        "bootstrap": bootstrap_info,
        "install": {
            "kit_version": install_result["kit_version"],
            "actions": install_result["actions"],
            "conflicts": install_result["conflicts"],
            "exclude_updated": install_result["exclude_updated"],
        },
        "repo_index": repo_index_written,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 2 if install_result["conflicts"] else 0
