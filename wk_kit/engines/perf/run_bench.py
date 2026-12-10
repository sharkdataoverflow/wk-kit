#!/usr/bin/env python3
"""Deterministic benchmark runner with warmup, metric extraction, and environment snapshot."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import platform
import re
import signal
import statistics
import subprocess
import sys
import time
from typing import Any

VALID_DIRECTIONS = {"lower", "higher"}


def parse_metric_spec(spec: str) -> dict[str, str]:
    """Parse NAME:DIRECTION:SOURCE specification."""
    parts = spec.split(":", 2)
    if len(parts) != 3:
        raise ValueError(
            f"Invalid --metric '{spec}'. Expected NAME:DIRECTION:SOURCE "
            "(e.g. p99_ms:lower:regex:P99=([0-9.]+))"
        )
    name, direction, source = parts[0].strip(), parts[1].strip().lower(), parts[2].strip()
    if not name or not re.match(r"^[A-Za-z0-9_.-]+$", name):
        raise ValueError(f"Invalid metric name '{name}' in '{spec}'.")
    if direction not in VALID_DIRECTIONS:
        raise ValueError(
            f"Invalid direction '{direction}' in '{spec}'. Expected one of {sorted(VALID_DIRECTIONS)}."
        )
    if source == "wall_ms":
        return {"name": name, "direction": direction, "kind": "wall_ms", "expr": "", "source": source}
    if source.startswith("regex:"):
        pattern = source[len("regex:") :]
        if not pattern:
            raise ValueError(f"Empty regex pattern in '{spec}'.")
        re.compile(pattern)
        return {"name": name, "direction": direction, "kind": "regex", "expr": pattern, "source": source}
    if source.startswith("regex_last:"):
        pattern = source[len("regex_last:") :]
        if not pattern:
            raise ValueError(f"Empty regex_last pattern in '{spec}'.")
        re.compile(pattern)
        return {"name": name, "direction": direction, "kind": "regex_last", "expr": pattern, "source": source}
    if source.startswith("json:"):
        path = source[len("json:") :]
        if not path:
            raise ValueError(f"Empty json path in '{spec}'.")
        return {"name": name, "direction": direction, "kind": "json", "expr": path, "source": source}
    if source.startswith("json_file:"):
        rest = source[len("json_file:") :]
        if ":" not in rest:
            raise ValueError(f"Invalid json_file source '{source}'. Expected json_file:<path>:<dot.path>.")
        file_part, dot_path = rest.rsplit(":", 1)
        if not file_part or not dot_path:
            raise ValueError(f"Invalid json_file source '{source}'. Expected json_file:<path>:<dot.path>.")
        return {
            "name": name,
            "direction": direction,
            "kind": "json_file",
            "file": file_part,
            "expr": dot_path,
            "source": source,
        }
    raise ValueError(
        f"Unsupported metric source '{source}' in '{spec}'. "
        "Supported: wall_ms, regex:<pat>, regex_last:<pat>, json:<dot.path>, json_file:<path>:<dot.path>."
    )


def extract_json_path(data: Any, dot_path: str) -> float:
    """Extract a numeric value from nested JSON objects/lists via dotted path."""
    cur: Any = data
    for segment in dot_path.split("."):
        if isinstance(cur, list):
            try:
                idx = int(segment)
            except ValueError as exc:
                raise ValueError(f"Expected integer index for list at '{segment}' in '{dot_path}'.") from exc
            try:
                cur = cur[idx]
            except IndexError as exc:
                raise ValueError(f"Index {idx} out of range in '{dot_path}'.") from exc
        elif isinstance(cur, dict):
            if segment not in cur:
                raise ValueError(f"Key '{segment}' not found in JSON path '{dot_path}'.")
            cur = cur[segment]
        else:
            raise ValueError(f"Cannot traverse '{segment}' on non-container value in '{dot_path}'.")
    if isinstance(cur, bool) or not isinstance(cur, (int, float)):
        raise ValueError(f"JSON path '{dot_path}' resolved to non-numeric value: {cur!r}")
    return float(cur)


def extract_metric_value(
    metric_spec: dict[str, str],
    stdout: str,
    stderr: str,
    wall_ms: float,
    cwd: Path,
) -> float:
    """Extract a single numeric metric sample from a benchmark run."""
    kind = metric_spec["kind"]
    if kind == "wall_ms":
        return float(wall_ms)

    combined = stdout + ("\n" + stderr if stderr else "")
    if kind in {"regex", "regex_last"}:
        matches = list(re.finditer(metric_spec["expr"], combined, re.MULTILINE))
        if not matches:
            raise ValueError(
                f"Metric '{metric_spec['name']}' regex did not match output: {metric_spec['expr']}"
            )
        match = matches[0] if kind == "regex" else matches[-1]
        raw_val = match.group(1) if match.lastindex else match.group(0)
        return float(raw_val.replace(",", "").strip())

    if kind == "json":
        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Metric '{metric_spec['name']}' failed to parse stdout as JSON: {exc}"
            ) from exc
        return extract_json_path(payload, metric_spec["expr"])

    if kind == "json_file":
        json_path = Path(metric_spec["file"])
        if not json_path.is_absolute():
            json_path = cwd / json_path
        if not json_path.is_file():
            raise ValueError(f"Metric '{metric_spec['name']}' JSON file not found: {json_path}")
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        return extract_json_path(payload, metric_spec["expr"])

    raise ValueError(f"Unknown metric kind: {kind}")


def percentile_linear(sorted_vals: list[float], p: float) -> float:
    """Compute linear-interpolated percentile (0 <= p <= 100) on a non-empty sorted list."""
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    rank = (p / 100.0) * (n - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return sorted_vals[lo]
    frac = rank - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def summarize_samples(samples: list[float], direction: str, source: str) -> dict[str, Any]:
    """Compute robust summary statistics for numeric benchmark samples."""
    if not samples:
        raise ValueError("Cannot summarize empty samples.")
    ordered = sorted(samples)
    count = len(ordered)
    med = float(statistics.median(ordered))
    avg = float(statistics.fmean(ordered))
    std = float(statistics.stdev(ordered)) if count >= 2 else 0.0
    q1 = percentile_linear(ordered, 25.0)
    q3 = percentile_linear(ordered, 75.0)
    iqr = float(q3 - q1)
    cv_pct = float((std / abs(avg)) * 100.0) if avg != 0.0 else 0.0
    return {
        "direction": direction,
        "source": source,
        "samples": [round(x, 6) for x in samples],
        "count": count,
        "median": round(med, 6),
        "mean": round(avg, 6),
        "min": round(ordered[0], 6),
        "max": round(ordered[-1], 6),
        "stddev": round(std, 6),
        "q1": round(q1, 6),
        "q3": round(q3, 6),
        "iqr": round(iqr, 6),
        "cv_pct": round(cv_pct, 4),
    }


def read_cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        try:
            for line in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.lower().startswith("model name") and ":" in line:
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or "unknown"


def read_cpu_governor() -> str:
    gov_path = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    if gov_path.is_file():
        try:
            return gov_path.read_text(encoding="utf-8").strip()
        except OSError:
            return "unavailable"
    return "unavailable"


def collect_environment(env_keys: list[str]) -> dict[str, Any]:
    selected_env = {key: os.environ.get(key, "<unset>") for key in sorted(set(env_keys))}
    return {
        "os": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "cpu_model": read_cpu_model(),
        "cpu_governor": read_cpu_governor(),
        "python_version": platform.python_version(),
        "env_vars": selected_env,
    }


def collect_git_info(repo_root: Path) -> dict[str, Any]:
    def _git(args: list[str]) -> tuple[int, str]:
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo_root), *args],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            return proc.returncode, proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return 1, ""

    rc, head = _git(["rev-parse", "HEAD"])
    if rc != 0 or not head:
        return {"is_git_repo": False, "head": None, "branch": None, "dirty": None, "dirty_files": []}
    _, branch = _git(["rev-parse", "--abbrev-ref", "HEAD"])
    _, porcelain = _git(["status", "--porcelain"])
    dirty_files = [line for line in porcelain.splitlines() if line.strip()]
    return {
        "is_git_repo": True,
        "head": head,
        "branch": branch or "HEAD",
        "dirty": bool(dirty_files),
        "dirty_files": dirty_files[:50],
    }


def execute_once(cmd: str, cwd: Path, timeout: float) -> tuple[int, str, str, float]:
    """Run the benchmark shell command once and measure wall-clock duration in milliseconds."""
    start = time.perf_counter()
    popen_kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "shell": True,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
    }
    use_process_group = os.name != "nt" and hasattr(os, "killpg")
    if use_process_group:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except BaseException:
        # Kill the entire process group on timeout or interrupt so shell children do not survive.
        if use_process_group:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait()
        raise
    wall_ms = (time.perf_counter() - start) * 1000.0
    return proc.returncode, stdout, stderr, wall_ms


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run a reproducible benchmark with warmup, metric extraction, and metadata capture."
    )
    parser.add_argument("--label", required=True, help="Run label (e.g. baseline or after).")
    parser.add_argument("--cmd", required=True, help="Shell command to execute for each benchmark run.")
    parser.add_argument("--cwd", default=".", help="Working directory for the benchmark command.")
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Git repository root for commit/dirty snapshot (defaults to --cwd).",
    )
    parser.add_argument("--output", required=True, help="Output JSON file path (recommended outside repo).")
    parser.add_argument(
        "--raw-dir",
        default=None,
        help="Directory to save per-run stdout/stderr logs (defaults to <output_stem>.raw).",
    )
    parser.add_argument(
        "--metric",
        action="append",
        default=[],
        help="Metric spec NAME:DIRECTION:SOURCE (repeatable; defaults to wall_ms:lower:wall_ms).",
    )
    parser.add_argument("--runs", type=int, default=5, help="Number of measured runs (default: 5).")
    parser.add_argument("--warmup", type=int, default=1, help="Number of warmup runs (default: 1).")
    parser.add_argument(
        "--timeout", type=float, default=300.0, help="Per-run timeout in seconds (default: 300)."
    )
    parser.add_argument(
        "--build-mode",
        default="unknown",
        help="Build mode label (e.g. release, relwithdebinfo, debug, interpreted).",
    )
    parser.add_argument("--workload", default="", help="Workload or input dataset description.")
    parser.add_argument(
        "--env-key",
        action="append",
        default=[],
        help="Explicit environment variable name to record (repeatable; avoids leaking secrets).",
    )
    parser.add_argument(
        "--allow-nonzero",
        action="store_true",
        help="Continue extracting metrics even if the command exits non-zero.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.runs < 1:
        print("Error: --runs must be >= 1", file=sys.stderr)
        return 1
    if args.warmup < 0:
        print("Error: --warmup must be >= 0", file=sys.stderr)
        return 1
    if args.timeout <= 0:
        print("Error: --timeout must be > 0", file=sys.stderr)
        return 1

    cwd = Path(args.cwd).resolve()
    if not cwd.is_dir():
        print(f"Error: --cwd directory does not exist: {cwd}", file=sys.stderr)
        return 1
    repo_root = Path(args.repo_root).resolve() if args.repo_root else cwd

    raw_metric_specs = args.metric if args.metric else ["wall_ms:lower:wall_ms"]
    try:
        metric_specs = [parse_metric_spec(spec) for spec in raw_metric_specs]
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    seen_names: set[str] = set()
    for spec in metric_specs:
        if spec["name"] in seen_names:
            print(f"Error: Duplicate metric name '{spec['name']}'.", file=sys.stderr)
            return 1
        seen_names.add(spec["name"])

    output_path = Path(args.output).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    raw_dir = Path(args.raw_dir).resolve() if args.raw_dir else output_path.with_suffix(".raw")
    raw_dir.mkdir(parents=True, exist_ok=True)

    warnings: list[str] = []
    if args.runs < 3:
        warnings.append(
            f"measured_runs={args.runs} is below recommended minimum (3); conclusion strength is reduced."
        )
    if args.build_mode.strip().lower() == "debug":
        warnings.append(
            "build_mode is 'debug'; debug builds distort compiler optimizations and are not valid for performance conclusions."
        )

    git_info = collect_git_info(repo_root)
    if git_info.get("dirty"):
        warnings.append("Target repository has uncommitted changes during benchmark run.")

    env_info = collect_environment(args.env_key)

    # Warmup runs
    for idx in range(1, args.warmup + 1):
        try:
            rc, stdout, stderr, wall_ms = execute_once(args.cmd, cwd, args.timeout)
        except subprocess.TimeoutExpired:
            print(f"Error: Warmup run {idx} timed out after {args.timeout}s.", file=sys.stderr)
            return 1
        log_file = raw_dir / f"warmup_{idx:02d}.log"
        log_file.write_text(
            f"# warmup {idx} | rc={rc} | wall_ms={wall_ms:.3f}\n"
            f"--- STDOUT ---\n{stdout}\n--- STDERR ---\n{stderr}\n",
            encoding="utf-8",
        )
        if rc != 0 and not args.allow_nonzero:
            print(
                f"Error: Warmup run {idx} failed with exit code {rc}. See {log_file}",
                file=sys.stderr,
            )
            return 1

    # Measured runs
    samples_by_metric: dict[str, list[float]] = {spec["name"]: [] for spec in metric_specs}
    runs_meta: list[dict[str, Any]] = []

    for idx in range(1, args.runs + 1):
        try:
            rc, stdout, stderr, wall_ms = execute_once(args.cmd, cwd, args.timeout)
        except subprocess.TimeoutExpired:
            print(f"Error: Measured run {idx} timed out after {args.timeout}s.", file=sys.stderr)
            return 1

        log_file = raw_dir / f"run_{idx:02d}.log"
        log_file.write_text(
            f"# run {idx} | rc={rc} | wall_ms={wall_ms:.3f}\n"
            f"--- STDOUT ---\n{stdout}\n--- STDERR ---\n{stderr}\n",
            encoding="utf-8",
        )

        if rc != 0 and not args.allow_nonzero:
            print(
                f"Error: Measured run {idx} failed with exit code {rc}. See {log_file}",
                file=sys.stderr,
            )
            return 1

        extracted: dict[str, float] = {}
        try:
            for spec in metric_specs:
                val = extract_metric_value(spec, stdout, stderr, wall_ms, cwd)
                extracted[spec["name"]] = round(val, 6)
                samples_by_metric[spec["name"]].append(val)
        except ValueError as exc:
            print(f"Error on run {idx}: {exc}. See {log_file}", file=sys.stderr)
            return 1

        runs_meta.append(
            {
                "index": idx,
                "returncode": rc,
                "wall_ms": round(wall_ms, 4),
                "raw_log": str(log_file),
                "extracted": extracted,
            }
        )

    metrics_summary = {
        spec["name"]: summarize_samples(samples_by_metric[spec["name"]], spec["direction"], spec["source"])
        for spec in metric_specs
    }

    payload = {
        "schema_version": 1,
        "label": args.label,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "command": args.cmd,
        "cwd": str(cwd),
        "build_mode": args.build_mode,
        "workload": args.workload,
        "warmup_runs": args.warmup,
        "measured_runs": args.runs,
        "timeout_seconds": args.timeout,
        "environment": env_info,
        "git": git_info,
        "metrics": metrics_summary,
        "runs": runs_meta,
        "warnings": warnings,
    }

    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output_path), "label": args.label, "metrics": metrics_summary, "warnings": warnings}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
