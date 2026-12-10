"""`wk sync` command: refresh repo-index wk block, run governance verification, and check kit drift."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

from wk_kit.config import resolve_engine_script, upsert_repo_index_wk
from wk_kit.detect import detect_repo_traits
from wk_kit.manifest import inspect_project_status, load_manifest


def register_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "sync",
        help="Refresh docs/generated/repo-index.json wk metadata, check governance docs, and report drift.",
    )
    parser.add_argument("target", nargs="?", default=".", help="Target repository root (default: current directory).")
    parser.add_argument(
        "--skip-bootstrap-check",
        action="store_true",
        help="Skip running the built-in governance bootstrap checker.",
    )
    parser.set_defaults(handler=run_sync)


def run_sync(args: argparse.Namespace) -> int:
    repo_root = Path(args.target).resolve()
    if not repo_root.is_dir():
        print(f"Error: target directory does not exist: {repo_root}", file=sys.stderr)
        return 1

    manifest = load_manifest(repo_root)
    if not manifest:
        print(
            json.dumps(
                {"ok": False, "error": f"{repo_root} is not wk-initialized. Run 'wk init {repo_root}' first."},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 1

    traits = detect_repo_traits(repo_root)
    repo_index_file = upsert_repo_index_wk(
        repo_root,
        mode=str(manifest.get("mode", "copy")),
        local_only=bool(manifest.get("local_only", False)),
        enabled_skills=list(manifest.get("skills", [])),
        traits=traits,
    )

    drift = inspect_project_status(repo_root, traits=traits)
    warnings: list[str] = []
    if drift["status"] != "ok":
        warnings.append(
            f"Project wk skills status is '{drift['status']}' "
            f"(installed={drift['kit_version']}, latest={drift['latest_kit_version']}); "
            "run 'wk upgrade --dry-run' to inspect."
        )
    missing_rec = drift.get("missing_recommended_skills") or []
    if missing_rec:
        warnings.append(
            f"Missing recommended wk skills {missing_rec}; "
            "run 'wk upgrade --sync-recommended' to enable them."
        )

    bootstrap_check: dict[str, Any] = {"ran": False}
    if not args.skip_bootstrap_check:
        checker = resolve_engine_script("bootstrap", "check_bootstrap.py")
        if checker.is_file():
            try:
                proc = subprocess.run(
                    [sys.executable, str(checker), str(repo_root)],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                bootstrap_check = {
                    "ran": True,
                    "returncode": proc.returncode,
                    "output": proc.stdout.strip().splitlines(),
                    "stderr": proc.stderr.strip(),
                }
            except (OSError, subprocess.TimeoutExpired) as exc:
                bootstrap_check = {
                    "ran": True,
                    "returncode": 1,
                    "output": [],
                    "stderr": f"bootstrap check failed: {exc}",
                }
        else:
            bootstrap_check = {"ran": False, "reason": f"checker not found: {checker}"}

    payload = {
        "ok": True,
        "repo": str(repo_root),
        "repo_index": str(repo_index_file),
        "drift": drift,
        "warnings": warnings,
        "bootstrap_check": bootstrap_check,
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0
