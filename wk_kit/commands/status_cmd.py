"""`wk status` command: inspect kit version, mode, and drift for one or all registered repos."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from wk_kit.config import load_registry
from wk_kit.manifest import inspect_project_status


def register_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "status",
        help="Show wk initialization, version drift, and managed file status.",
    )
    parser.add_argument("target", nargs="?", default=".", help="Target repository root (ignored if --all is set).")
    parser.add_argument("--all", action="store_true", help="Inspect all registered repositories.")
    parser.set_defaults(handler=run_status)


def run_status(args: argparse.Namespace) -> int:
    if args.all:
        reg = load_registry()
        results = [inspect_project_status(Path(p)) for p in sorted(reg.get("projects", {}).keys())]
        print(json.dumps({"count": len(results), "projects": results}, indent=2, ensure_ascii=False))
        return 0

    status = inspect_project_status(Path(args.target).resolve())
    print(json.dumps(status, indent=2, ensure_ascii=False))
    return 0 if status.get("initialized") else 1
