"""`wk upgrade` command: 3-state SHA-256 protected upgrade for one repo or all registered repos."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from wk_kit.config import (
    ALL_PROJECT_SKILLS,
    load_registry,
    load_repo_index,
    prune_stale_projects,
    register_project,
    upsert_repo_index_wk,
)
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
    parser.add_argument(
        "--add-skills",
        default=None,
        help=f"Comma-separated additional skills to enable alongside existing ones (choices: {','.join(ALL_PROJECT_SKILLS)}).",
    )
    parser.add_argument(
        "--sync-recommended",
        action="store_true",
        help="Automatically enable any missing recommended skills detected for each repository.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files.")
    parser.add_argument("--force", action="store_true", help="Overwrite locally modified managed files.")
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Remove stale (non-existent) project entries from the local registry (requires --all).",
    )
    parser.set_defaults(handler=run_upgrade)


def _upgrade_one(
    repo_root: Path,
    mode_override: str | None,
    dry_run: bool,
    force: bool,
    add_skills: list[str] | None = None,
    sync_recommended: bool = False,
) -> dict[str, Any]:
    if not repo_root.is_dir():
        return {
            "repo": str(repo_root),
            "ok": False,
            "status": "stale",
            "error": "directory does not exist (stale registry entry)",
        }
    try:
        manifest = load_manifest(repo_root)
    except ValueError as exc:
        return {
            "repo": str(repo_root),
            "ok": False,
            "status": "corrupted-manifest",
            "error": str(exc),
        }
    if not manifest:
        return {"repo": str(repo_root), "ok": False, "error": "not initialized (missing .agents/wk-manifest.json)"}

    # Pre-validate repo-index.json before mutating skills/manifest so --all stays isolated on corrupted repos.
    if not dry_run:
        try:
            load_repo_index(repo_root)
        except ValueError as exc:
            return {
                "repo": str(repo_root),
                "ok": False,
                "status": "corrupted-repo-index",
                "error": str(exc),
            }

    mode = mode_override or str(manifest.get("mode", "copy"))
    local_only = bool(manifest.get("local_only", False))
    existing_skills = list(manifest.get("skills", []))
    traits = detect_repo_traits(repo_root)
    requested_extra = list(add_skills or [])
    if sync_recommended:
        requested_extra.extend(traits["recommended_skills"])
    extra = sorted(set(requested_extra))
    added_skills = [s for s in extra if s not in existing_skills]
    skills = sorted(set(existing_skills) | set(added_skills))
    missing_recommended_skills = sorted(set(traits["recommended_skills"]) - set(skills))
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
        "added_skills": added_skills,
        "missing_recommended_skills": missing_recommended_skills,
        "actions": result["actions"],
        "conflicts": result["conflicts"],
    }


def run_upgrade(args: argparse.Namespace) -> int:
    add_skills: list[str] = []
    if args.add_skills is not None:
        add_skills = [s.strip() for s in args.add_skills.split(",") if s.strip()]
        if not add_skills:
            print(
                f"Error: --add-skills requires at least one skill. Allowed: {', '.join(ALL_PROJECT_SKILLS)}.",
                file=sys.stderr,
            )
            return 1
        invalid = list(dict.fromkeys(s for s in add_skills if s not in ALL_PROJECT_SKILLS))
        if invalid:
            print(
                f"Error: unknown skills {invalid}. Allowed: {', '.join(ALL_PROJECT_SKILLS)}.",
                file=sys.stderr,
            )
            return 1

    if args.prune and not args.all:
        print("Error: --prune requires --all.", file=sys.stderr)
        return 1

    if args.all:
        pruned: list[str] | None = None
        if args.prune:
            pruned = prune_stale_projects(dry_run=args.dry_run)
        reg = load_registry()
        stale_set = set(pruned or [])
        projects = [
            Path(p)
            for p in sorted(reg.get("projects", {}).keys())
            if not (args.prune and args.dry_run and p in stale_set)
        ]
        results = [
            _upgrade_one(
                p,
                args.mode,
                args.dry_run,
                args.force,
                add_skills=add_skills,
                sync_recommended=args.sync_recommended,
            )
            for p in projects
        ]
        stale_count = sum(1 for r in results if r.get("status") == "stale")
        if stale_count > 0:
            print(
                f"Note: {stale_count} stale registered project(s) no longer exist; "
                "run 'wk upgrade --all --prune' or 'wk status --all --prune' to remove them.",
                file=sys.stderr,
            )
        missing_rec_count = sum(1 for r in results if r.get("missing_recommended_skills"))
        if missing_rec_count > 0:
            print(
                f"Note: {missing_rec_count} registered project(s) are missing recommended wk skills; "
                "run 'wk upgrade --all --sync-recommended' to enable them.",
                file=sys.stderr,
            )
        had_issue = any(not r.get("ok", False) for r in results)
        payload: dict[str, Any] = {"count": len(results), "results": results}
        if pruned is not None:
            payload["would_prune" if args.dry_run else "pruned"] = pruned
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 2 if had_issue else 0

    repo_root = Path(args.target).resolve()
    res = _upgrade_one(
        repo_root,
        args.mode,
        args.dry_run,
        args.force,
        add_skills=add_skills,
        sync_recommended=args.sync_recommended,
    )
    if res.get("missing_recommended_skills"):
        print(
            f"Note: missing recommended wk skills {res['missing_recommended_skills']}; "
            "run 'wk upgrade --sync-recommended' to enable them.",
            file=sys.stderr,
        )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if "error" in res:
        return 1
    return 2 if res.get("conflicts") else 0
