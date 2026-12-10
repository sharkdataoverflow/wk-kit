"""`wk status` command: inspect kit version, mode, and drift for one or all registered repos."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from wk_kit.config import load_registry, prune_stale_projects
from wk_kit.manifest import inspect_project_status


def register_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "status",
        help="Show wk initialization, version drift, and managed file status.",
    )
    parser.add_argument("target", nargs="?", default=".", help="Target repository root (ignored if --all is set).")
    parser.add_argument("--all", action="store_true", help="Inspect all registered repositories.")
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Remove stale (non-existent) project entries from the local registry (requires --all).",
    )
    parser.set_defaults(handler=run_status)


def run_status(args: argparse.Namespace) -> int:
    if args.prune and not args.all:
        print("Error: --prune requires --all.", file=sys.stderr)
        return 1

    if args.all:
        pruned: list[str] | None = None
        if args.prune:
            pruned = prune_stale_projects()
        reg = load_registry()
        results = [inspect_project_status(Path(p)) for p in sorted(reg.get("projects", {}).keys())]
        stale_count = sum(1 for item in results if item.get("status") == "stale")
        if stale_count > 0:
            print(
                f"Note: {stale_count} stale registered project(s) no longer exist; "
                "run 'wk status --all --prune' to remove them.",
                file=sys.stderr,
            )
        missing_rec_count = sum(1 for item in results if item.get("missing_recommended_skills"))
        if missing_rec_count > 0:
            print(
                f"Note: {missing_rec_count} registered project(s) are missing recommended wk skills; "
                "run 'wk upgrade --all --sync-recommended' to enable them.",
                file=sys.stderr,
            )
        payload: dict[str, Any] = {"count": len(results), "projects": results}
        if pruned is not None:
            payload["pruned"] = pruned
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    status = inspect_project_status(Path(args.target).resolve())
    if status.get("missing_recommended_skills"):
        print(
            f"Note: missing recommended wk skills {status['missing_recommended_skills']}; "
            "run 'wk upgrade --sync-recommended' to enable them.",
            file=sys.stderr,
        )
    print(json.dumps(status, indent=2, ensure_ascii=False))
    return 0 if status.get("initialized") and status.get("status") != "corrupted-manifest" else 1
