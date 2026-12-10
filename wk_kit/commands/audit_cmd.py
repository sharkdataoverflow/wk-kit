"""`wk audit` command: C/C++ static analysis using repo-index.json defaults."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys
from typing import Any

from wk_kit.config import get_wk_cfg, resolve_engine_script


def register_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "audit",
        help="Run C/C++ static analysis using repo-index.json defaults.",
    )
    parser.add_argument("--root", default=".", help="Target repository root (default: current directory).")
    parser.add_argument("--compile-db", default=None, help="Override compile_commands.json path.")
    parser.add_argument("--output", default=None, help="Override parent output directory (default: docs/reports/audit).")
    parser.add_argument("--profile", default=None, help="Override analyzer profile (default from repo-index.json).")
    parser.add_argument("--exclude", action="append", default=None, help="Additional exclude paths (repeatable).")
    parser.add_argument("--changed-since", default=None, help="Incremental audit against a git revision.")
    parser.add_argument("--commit", default=None, help="Incremental audit for a single git commit (excludes dirty worktree).")
    parser.add_argument("--skip-cppcheck", action="store_true", help="Skip cppcheck and run clang-tidy only.")
    parser.add_argument("--baseline", default=None, help="Optional false-positives baseline JSON to compare after analysis.")
    parser.add_argument("--dry-run", action="store_true", help="Print resolved audit engine command without executing.")
    parser.set_defaults(handler=run_audit)


def build_audit_command(args: argparse.Namespace) -> tuple[list[str], Path, Path]:
    repo_root = Path(args.root).resolve()
    wk_cfg = get_wk_cfg(repo_root)
    audit_cfg = wk_cfg.get("audit", {}) if isinstance(wk_cfg.get("audit"), dict) else {}
    paths_cfg = wk_cfg.get("paths", {}) if isinstance(wk_cfg.get("paths"), dict) else {}

    compile_db = args.compile_db or audit_cfg.get("compile_db")
    if not compile_db:
        compile_db = f"/tmp/wk-{repo_root.name}/build/compile_commands.json"

    reports_root = paths_cfg.get("reports_root", "docs/reports")
    out_dir = Path(args.output).resolve() if args.output else (repo_root / reports_root / "audit").resolve()
    profile = args.profile or audit_cfg.get("default_profile", "default,exception")

    excludes: list[str] = list(audit_cfg.get("exclude_paths", []))
    if args.exclude:
        for ex in args.exclude:
            if ex not in excludes:
                excludes.append(ex)

    script = resolve_engine_script("audit", "run_static_analysis.py")
    cmd = [
        sys.executable,
        str(script),
        "--root",
        str(repo_root),
        "--compile-db",
        str(compile_db),
        "--output",
        str(out_dir),
        "--profile",
        str(profile),
    ]
    for ex in excludes:
        cmd.extend(["--exclude", ex])
    changed_since = getattr(args, "changed_since", None)
    commit = getattr(args, "commit", None)
    skip_cppcheck = bool(getattr(args, "skip_cppcheck", False))

    if changed_since is not None and commit is not None:
        raise ValueError("--changed-since and --commit are mutually exclusive.")
    if changed_since is not None:
        changed_since = changed_since.strip()
        if not changed_since or changed_since.startswith("-"):
            raise ValueError("--changed-since must be a non-empty Git revision not starting with '-'.")
        cmd.extend(["--changed-since", changed_since])
    if commit is not None:
        commit = commit.strip()
        if not commit or commit.startswith("-"):
            raise ValueError("--commit must be a non-empty Git commit revision not starting with '-'.")
        cmd.extend(["--commit", commit])
    if skip_cppcheck:
        cmd.append("--skip-cppcheck")
    return cmd, script, out_dir


def run_audit(args: argparse.Namespace) -> int:
    try:
        cmd, script, out_dir = build_audit_command(args)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.dry_run:
        print(shlex.join(cmd))
        return 0
    if not script.is_file():
        print(f"Error: audit engine script not found: {script}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    if args.baseline:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, text=True, check=False)
        if proc.stdout:
            sys.stdout.write(proc.stdout)
    else:
        proc = subprocess.run(cmd, check=False)

    if proc.returncode not in (0, 2):
        return proc.returncode

    if args.baseline:
        # Early validation failures exit 2 with diagnostics on stderr and no JSON on stdout.
        if proc.returncode == 2 and not (proc.stdout or "").strip():
            return proc.returncode
        compare_script = resolve_engine_script("audit", "compare_baseline.py")
        if not compare_script.is_file():
            print(f"Error: baseline comparison script not found: {compare_script}", file=sys.stderr)
            return 1
        findings_path: Path | None = None
        try:
            summary = json.loads(proc.stdout or "")
            raw_findings = summary.get("artifacts", {}).get("analyzer_findings") if isinstance(summary, dict) else None
            if isinstance(raw_findings, str) and raw_findings:
                findings_path = Path(raw_findings)
        except json.JSONDecodeError as exc:
            print(f"Error: failed to parse audit engine JSON output for baseline comparison: {exc}", file=sys.stderr)
            return 1
        if findings_path is None or not findings_path.is_file():
            print("Error: audit engine did not produce analyzer-findings.json for baseline comparison.", file=sys.stderr)
            return 1
        cmp_proc = subprocess.run(
            [
                sys.executable,
                str(compare_script),
                "--findings",
                str(findings_path),
                "--baseline",
                str(args.baseline),
                "--output",
                str(findings_path.parent / "baseline-diff.json"),
            ],
            check=False,
        )
        if cmp_proc.returncode != 0:
            return cmp_proc.returncode
    return proc.returncode
