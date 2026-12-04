"""`wk upgrade` command: 3-state SHA-256 protected upgrade for one repo or all registered repos."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from wk_kit.config import load_registry, register_project, upsert_repo_index_wk
from wk_kit.detect import detect_repo_traits
from wk_kit.manifest import install_or_upgrade_skills, load_manifest


def register_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "upgrade",
        help="Safely upgrade project-local wk skills using SHA-256 hash protection.",
    )
    parser.add_argument("target", nargs="?", default=".", help="Target repository root (ignored if --all is set).")
    parser.add_argument("--all", action="store_true", help="Upgrade all repositories registered in local wk registry.")
    parser.add_argument(
        "--mode",
        choices=("copy", "symlink"),
        default=None,
        help="Optional mode override (defaults to mode recorded in wk-manifest.json).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files.")
    parser.add_argument("--force", action="store_true", help="Overwrite locally modified managed files.")
    parser.set_defaults(handler=run_upgrade)


def _upgrade_one(repo_root: Path, mode_override: str | None, dry_run: bool, force: bool) -> dict[str, Any]:
    if not repo_root.is_dir():
        return {"repo": str(repo_root), "ok": False, "error": "directory does not exist"}
    manifest = load_manifest(repo_root)
    if not manifest:
        return {"repo": str(repo_root), "ok": False, "error": "not initialized (missing .agents/wk-manifest.json)"}

    mode = mode_override or str(manifest.get("mode", "copy"))
    local_only = bool(manifest.get("local_only", False))
    skills = list(manifest.get("skills", []))
    prev_version = str(manifest.get("kit_version", "unknown"))

    result = install_or_upgrade_skills(
        repo_root,
        skills,
        mode=mode,
        local_only=local_only,
        dry_run=dry_run,
        force=force,
    )

    if not dry_run:
        traits = detect_repo_traits(repo_root)
        upsert_repo_index_wk(
            repo_root,
            mode=mode,
            local_only=local_only,
            enabled_skills=skills,
            traits=traits,
        )
        register_project(repo_root, mode=mode, skills=skills, local_only=local_only)

    return {
        "repo": str(repo_root),
        "ok": len(result["conflicts"]) == 0,
        "previous_version": prev_version,
        "kit_version": result["kit_version"],
        "mode": mode,
        "dry_run": dry_run,
        "actions": result["actions"],
        "conflicts": result["conflicts"],
    }


def run_upgrade(args: argparse.Namespace) -> int:
    if args.all:
        reg = load_registry()
        projects = [Path(p) for p in sorted(reg.get("projects", {}).keys())]
        results = [_upgrade_one(p, args.mode, args.dry_run, args.force) for p in projects]
        had_issue = any(not r.get("ok", False) for r in results)
        print(json.dumps({"count": len(results), "results": results}, indent=2, ensure_ascii=False))
        return 2 if had_issue else 0

    repo_root = Path(args.target).resolve()
    res = _upgrade_one(repo_root, args.mode, args.dry_run, args.force)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if "error" in res:
        return 1
    return 2 if res.get("conflicts") else 0
