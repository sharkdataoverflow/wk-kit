#!/usr/bin/env python3
"""Unified `wk` CLI entrypoint."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys
from typing import Any

from wk_kit import KIT_VERSION
from wk_kit.commands import audit_cmd, init_cmd, perf_cmd, status_cmd, sync_cmd, upgrade_cmd, validate_cmd
from wk_kit.config import DOCS_TEMPLATES_ROOT


def _register_template_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "template",
        help="Print or copy canonical unified document templates (report or plan).",
    )
    parser.add_argument("kind", choices=("report", "plan"), help="Template kind to emit.")
    parser.add_argument("--out", default=None, help="Optional file path to write the template to.")
    parser.set_defaults(handler=_run_template)


def _run_template(args: argparse.Namespace) -> int:
    mapping = {
        "report": DOCS_TEMPLATES_ROOT / "report-envelope.md",
        "plan": DOCS_TEMPLATES_ROOT / "exec-plan-card.md",
    }
    src = mapping[args.kind]
    if not src.is_file():
        print(f"Error: template not found: {src}", file=sys.stderr)
        return 1
    if args.out:
        dst = Path(args.out).resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        print(str(dst))
    else:
        sys.stdout.write(src.read_text(encoding="utf-8"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wk",
        description="Unified thin-wrapper engineering workflow kit (init/sync, audit-cpp, perf).",
    )
    parser.add_argument("--version", action="version", version=f"wk-kit {KIT_VERSION}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_cmd.register_parser(subparsers)
    upgrade_cmd.register_parser(subparsers)
    status_cmd.register_parser(subparsers)
    sync_cmd.register_parser(subparsers)
    audit_cmd.register_parser(subparsers)
    perf_cmd.register_parser(subparsers)
    validate_cmd.register_parser(subparsers)
    _register_template_parser(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
