"""`wk validate` command: unified validation for reports, exec-plan cards, comparison cross-checks, and kit drift."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

from wk_kit.docs_contract import validate_exec_plan_card, validate_unified_report
from wk_kit.manifest import inspect_project_status


def register_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "validate",
        help="Validate unified wk reports, exec-plan cards, comparison consistency, and kit drift.",
    )
    parser.add_argument("--repo", default=".", help="Target repository root (default: current directory).")
    parser.add_argument("--report", default=None, help="Path to unified report Markdown file.")
    parser.add_argument("--plan", action="append", default=[], help="Path to exec-plan card Markdown file (repeatable).")
    parser.add_argument("--comparison", default=None, help="Optional comparison.json to cross-check against report frontmatter status.")
    parser.add_argument("--expect-clean-repo", action="store_true", help="Require clean git working tree.")
    parser.set_defaults(handler=run_validate)


def _check_clean_git(repo_root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if proc.returncode != 0:
        return [f"Unable to check git status at {repo_root}: {proc.stderr.strip()}"]
    dirty = [line for line in proc.stdout.splitlines() if line.strip()]
    if dirty:
        return [f"Repository is not clean ({len(dirty)} dirty entries): {', '.join(dirty[:5])}"]
    return []


def run_validate(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo).resolve()
    errors: list[str] = []
    warnings: list[str] = []
    details: dict[str, Any] = {}

    if not args.report and not args.plan and not args.expect_clean_repo:
        print("Error: Provide at least one of --report, --plan, or --expect-clean-repo.", file=sys.stderr)
        return 1

    # Always emit a non-blocking drift warning if repo is wk-initialized and outdated
    drift = inspect_project_status(repo_root)
    details["drift"] = {"initialized": drift.get("initialized", False), "status": drift.get("status")}
    if drift.get("initialized") and drift.get("status") != "ok":
        warnings.append(
            f"wk project skills status is '{drift['status']}' "
            f"(installed={drift.get('kit_version')}, latest={drift.get('latest_kit_version')}); "
            "run 'wk upgrade --dry-run' to review."
        )

    report_fm: dict[str, Any] = {}
    if args.report:
        rep_errors, rep_warnings, rep_info = validate_unified_report(Path(args.report))
        errors.extend(rep_errors)
        warnings.extend(rep_warnings)
        details["report"] = rep_info
        report_fm = rep_info.get("frontmatter", {}) if isinstance(rep_info, dict) else {}

    if args.comparison:
        comp_path = Path(args.comparison)
        if not comp_path.is_file():
            errors.append(f"comparison file not found: {comp_path}")
        else:
            try:
                comp_data = json.loads(comp_path.read_text(encoding="utf-8"))
                comp_verdict = str(comp_data.get("verdict", ""))
                rep_status = str(report_fm.get("status", ""))
                details["comparison_verdict"] = comp_verdict
                if rep_status == "success" and comp_verdict != "success":
                    errors.append(
                        f"Report frontmatter status is 'success' but comparison.json verdict is '{comp_verdict}'."
                    )
                if comp_verdict == "regressed" and rep_status not in {"regressed", "failed"}:
                    errors.append(
                        f"comparison.json verdict is 'regressed' but report frontmatter status is '{rep_status}'."
                    )
            except json.JSONDecodeError as exc:
                errors.append(f"Invalid comparison JSON: {exc}")

    plan_infos: list[dict[str, Any]] = []
    for plan_arg in args.plan:
        p_errors, p_warnings, p_info = validate_exec_plan_card(Path(plan_arg))
        errors.extend(f"[{plan_arg}] {err}" for err in p_errors)
        warnings.extend(f"[{plan_arg}] {w}" for w in p_warnings)
        plan_infos.append({"path": plan_arg, "info": p_info})
    if plan_infos:
        details["plans"] = plan_infos

    if args.expect_clean_repo:
        errors.extend(_check_clean_git(repo_root))

    ok = len(errors) == 0
    print(json.dumps({"ok": ok, "errors": errors, "warnings": warnings, "details": details}, indent=2, ensure_ascii=False))
    return 0 if ok else 1
