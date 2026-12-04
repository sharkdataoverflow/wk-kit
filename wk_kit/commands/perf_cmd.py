"""`wk perf` command: reproducible benchmark and statistical comparison runner."""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
from typing import Any

from wk_kit.config import load_repo_index, make_run_id, resolve_engine_script


def register_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "perf",
        help="Run reproducible benchmarks and statistical comparisons.",
    )
    perf_sub = parser.add_subparsers(dest="perf_action", required=True)

    bench_p = perf_sub.add_parser("bench", help="Run baseline or after benchmark and save JSON under docs/reports/perf/<run-id>/.")
    bench_p.add_argument("--repo", default=".", help="Target repository root (default: current directory).")
    bench_p.add_argument("--run-id", default=None, help="Run ID directory name (auto-generated if omitted).")
    bench_p.add_argument("--label", required=True, help="Run label (e.g. baseline or after).")
    bench_p.add_argument("--cmd", required=True, help="Benchmark shell command.")
    bench_p.add_argument("--metric", action="append", default=[], help="Metric spec NAME:DIRECTION:SOURCE (repeatable).")
    bench_p.add_argument("--runs", type=int, default=5, help="Measured runs (default: 5).")
    bench_p.add_argument("--warmup", type=int, default=1, help="Warmup runs (default: 1).")
    bench_p.add_argument("--timeout", type=float, default=300.0, help="Per-run timeout seconds (default: 300).")
    bench_p.add_argument("--build-mode", default=None, help="Build mode (default from repo-index.json).")
    bench_p.add_argument("--workload", default="", help="Workload description.")
    bench_p.add_argument("--env-key", action="append", default=[], help="Explicit env var name to record.")
    bench_p.add_argument("--output", default=None, help="Explicit output JSON path (overrides docs/reports/perf/<run-id>/<label>.json).")
    bench_p.set_defaults(handler=run_perf_bench)

    cmp_p = perf_sub.add_parser("compare", help="Statistically compare baseline.json and after.json.")
    cmp_p.add_argument("--repo", default=".", help="Target repository root (default: current directory).")
    cmp_p.add_argument("--run-id", default=None, help="Run ID directory under docs/reports/perf/.")
    cmp_p.add_argument("--baseline", default=None, help="Explicit baseline.json path.")
    cmp_p.add_argument("--after", default=None, help="Explicit after.json path.")
    cmp_p.add_argument("--primary", default=None, help="Primary metric name.")
    cmp_p.add_argument("--threshold-pct", type=float, default=3.0, help="Minimum median improvement %% for success.")
    cmp_p.add_argument("--guardrail", action="append", default=[], help="Guardrail spec METRIC[:MAX_REGRESSION_PCT].")
    cmp_p.add_argument("--min-runs", type=int, default=3, help="Minimum samples per side.")
    cmp_p.add_argument("--max-cv-pct", type=float, default=15.0, help="Maximum acceptable CV%%.")
    cmp_p.add_argument("--output", default=None, help="Explicit comparison.json path.")
    cmp_p.add_argument("--markdown-out", default=None, help="Explicit comparison.md path.")
    cmp_p.set_defaults(handler=run_perf_compare)


def _perf_run_dir(repo_root: Path, run_id: str) -> Path:
    index = load_repo_index(repo_root)
    wk_cfg = index.get("wk", {}) if isinstance(index.get("wk"), dict) else {}
    paths_cfg = wk_cfg.get("paths", {}) if isinstance(wk_cfg.get("paths"), dict) else {}
    reports_root = paths_cfg.get("reports_root", "docs/reports")
    return (repo_root / reports_root / "perf" / run_id).resolve()


def run_perf_bench(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo).resolve()
    script = resolve_engine_script("perf", "run_bench.py")
    if not script.is_file():
        print(f"Error: perf engine run_bench.py not found: {script}", file=sys.stderr)
        return 1

    index = load_repo_index(repo_root)
    wk_cfg = index.get("wk", {}) if isinstance(index.get("wk"), dict) else {}
    perf_cfg = wk_cfg.get("perf", {}) if isinstance(wk_cfg.get("perf"), dict) else {}

    run_id = args.run_id or make_run_id(repo_root)
    run_dir = _perf_run_dir(repo_root, run_id)
    out_json = Path(args.output).resolve() if args.output else (run_dir / f"{args.label}.json")
    build_mode = args.build_mode or perf_cfg.get("default_build_mode", "release")

    cmd = [
        sys.executable,
        str(script),
        "--label",
        args.label,
        "--cmd",
        args.cmd,
        "--cwd",
        str(repo_root),
        "--repo-root",
        str(repo_root),
        "--output",
        str(out_json),
        "--runs",
        str(args.runs),
        "--warmup",
        str(args.warmup),
        "--timeout",
        str(args.timeout),
        "--build-mode",
        str(build_mode),
        "--workload",
        args.workload,
    ]
    for metric in args.metric:
        cmd.extend(["--metric", metric])
    for key in args.env_key:
        cmd.extend(["--env-key", key])

    proc = subprocess.run(cmd, check=False)
    return proc.returncode


def run_perf_compare(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo).resolve()
    script = resolve_engine_script("perf", "compare_perf.py")
    if not script.is_file():
        print(f"Error: perf engine compare_perf.py not found: {script}", file=sys.stderr)
        return 1

    if args.run_id:
        run_dir = _perf_run_dir(repo_root, args.run_id)
        baseline_path = Path(args.baseline).resolve() if args.baseline else (run_dir / "baseline.json")
        after_path = Path(args.after).resolve() if args.after else (run_dir / "after.json")
        out_json = Path(args.output).resolve() if args.output else (run_dir / "comparison.json")
        out_md = Path(args.markdown_out).resolve() if args.markdown_out else (run_dir / "comparison.md")
    else:
        if not args.baseline or not args.after:
            print("Error: provide either --run-id or both --baseline and --after.", file=sys.stderr)
            return 1
        baseline_path = Path(args.baseline).resolve()
        after_path = Path(args.after).resolve()
        out_json = Path(args.output).resolve() if args.output else (after_path.parent / "comparison.json")
        out_md = Path(args.markdown_out).resolve() if args.markdown_out else (after_path.parent / "comparison.md")

    cmd = [
        sys.executable,
        str(script),
        "--baseline",
        str(baseline_path),
        "--after",
        str(after_path),
        "--threshold-pct",
        str(args.threshold_pct),
        "--min-runs",
        str(args.min_runs),
        "--max-cv-pct",
        str(args.max_cv_pct),
        "--output",
        str(out_json),
        "--markdown-out",
        str(out_md),
    ]
    if args.primary:
        cmd.extend(["--primary", args.primary])
    for guardrail in args.guardrail:
        cmd.extend(["--guardrail", guardrail])

    proc = subprocess.run(cmd, check=False)
    return proc.returncode
