#!/usr/bin/env python3
"""Statistically compare baseline and after benchmark JSON artifacts."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import random
import statistics
import sys
from typing import Any


def parse_guardrail(spec: str) -> tuple[str, float]:
    """Parse METRIC[:MAX_REGRESSION_PCT] guardrail specification."""
    if ":" in spec:
        name, pct_str = spec.split(":", 1)
        max_reg = float(pct_str.strip())
    else:
        name, max_reg = spec, 5.0
    name = name.strip()
    if not name:
        raise ValueError(f"Empty metric name in guardrail '{spec}'.")
    if max_reg < 0:
        raise ValueError(f"Guardrail max regression must be >= 0 in '{spec}'.")
    return name, max_reg


def relative_improvement_pct(baseline_val: float, after_val: float, direction: str) -> float:
    """Return signed relative improvement % (positive = better, negative = worse)."""
    if baseline_val == 0.0:
        if after_val == 0.0:
            return 0.0
        better = (after_val < 0.0) if direction == "lower" else (after_val > 0.0)
        return 100.0 if better else -100.0
    if direction == "lower":
        return ((baseline_val - after_val) / abs(baseline_val)) * 100.0
    return ((after_val - baseline_val) / abs(baseline_val)) * 100.0


def bootstrap_median_improvement_ci(
    baseline_samples: list[float],
    after_samples: list[float],
    direction: str,
    iterations: int = 2000,
    seed: int = 42,
) -> tuple[float, float]:
    """Deterministic non-parametric 95% bootstrap CI for relative median improvement %."""
    rng = random.Random(seed)
    n_b = len(baseline_samples)
    n_a = len(after_samples)
    if n_b == 0 or n_a == 0:
        return (0.0, 0.0)
    if n_b == 1 and n_a == 1:
        val = relative_improvement_pct(baseline_samples[0], after_samples[0], direction)
        return (val, val)

    diffs: list[float] = []
    for _ in range(iterations):
        b_draw = [baseline_samples[rng.randrange(n_b)] for _ in range(n_b)]
        a_draw = [after_samples[rng.randrange(n_a)] for _ in range(n_a)]
        b_med = statistics.median(b_draw)
        a_med = statistics.median(a_draw)
        diffs.append(relative_improvement_pct(b_med, a_med, direction))

    diffs.sort()
    lo_idx = max(0, int(math.floor(0.025 * (iterations - 1))))
    hi_idx = min(iterations - 1, int(math.ceil(0.975 * (iterations - 1))))
    return (round(diffs[lo_idx], 4), round(diffs[hi_idx], 4))


def relative_spread_pct(metric_stats: dict[str, Any]) -> float:
    med = float(metric_stats["median"])
    spread = max(float(metric_stats.get("iqr", 0.0)), float(metric_stats.get("stddev", 0.0)))
    if med == 0.0:
        return 0.0
    return (spread / abs(med)) * 100.0


def analyze_metric(
    name: str,
    b_stats: dict[str, Any],
    a_stats: dict[str, Any],
    bootstrap_iters: int,
) -> dict[str, Any]:
    direction = b_stats["direction"]
    b_med = float(b_stats["median"])
    a_med = float(a_stats["median"])
    imp_pct = relative_improvement_pct(b_med, a_med, direction)
    noise_pct = math.hypot(relative_spread_pct(b_stats), relative_spread_pct(a_stats))
    ci_low, ci_high = bootstrap_median_improvement_ci(
        [float(x) for x in b_stats["samples"]],
        [float(x) for x in a_stats["samples"]],
        direction,
        iterations=bootstrap_iters,
    )
    statistically_improved = ci_low > 0.0 and imp_pct > noise_pct
    statistically_regressed = ci_high < 0.0 and abs(imp_pct) > noise_pct
    return {
        "name": name,
        "direction": direction,
        "baseline_count": int(b_stats["count"]),
        "after_count": int(a_stats["count"]),
        "baseline_median": round(b_med, 6),
        "after_median": round(a_med, 6),
        "delta_abs": round(a_med - b_med, 6),
        "improvement_pct": round(imp_pct, 4),
        "baseline_cv_pct": float(b_stats.get("cv_pct", 0.0)),
        "after_cv_pct": float(a_stats.get("cv_pct", 0.0)),
        "baseline_iqr": float(b_stats.get("iqr", 0.0)),
        "after_iqr": float(a_stats.get("iqr", 0.0)),
        "combined_noise_pct": round(noise_pct, 4),
        "ci95_low_pct": ci_low,
        "ci95_high_pct": ci_high,
        "statistically_improved": statistically_improved,
        "statistically_regressed": statistically_regressed,
    }


def check_comparability(
    baseline: dict[str, Any],
    after: dict[str, Any],
    primary: str,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if baseline.get("command") != after.get("command"):
        errors.append("Benchmark command differs between baseline and after.")
    if baseline.get("build_mode") != after.get("build_mode"):
        errors.append(
            f"build_mode differs: baseline={baseline.get('build_mode')!r} vs after={after.get('build_mode')!r}."
        )
    if (baseline.get("workload") or "") != (after.get("workload") or ""):
        errors.append(
            f"workload differs: baseline={baseline.get('workload')!r} vs after={after.get('workload')!r}."
        )

    b_metrics = baseline.get("metrics", {})
    a_metrics = after.get("metrics", {})
    if primary not in b_metrics or primary not in a_metrics:
        errors.append(f"Primary metric '{primary}' missing from baseline or after.")
    elif b_metrics[primary].get("direction") != a_metrics[primary].get("direction"):
        errors.append(f"Primary metric '{primary}' direction differs between baseline and after.")

    if str(baseline.get("build_mode", "")).strip().lower() == "debug":
        errors.append("Debug build_mode is not valid for performance conclusions.")

    if baseline.get("cwd") != after.get("cwd"):
        warnings.append("Working directory differs between baseline and after.")

    b_env = baseline.get("environment", {})
    a_env = after.get("environment", {})
    for key in ("os", "machine", "cpu_count", "cpu_model", "cpu_governor"):
        if b_env.get(key) != a_env.get(key):
            warnings.append(
                f"Environment '{key}' differs: baseline={b_env.get(key)!r} vs after={a_env.get(key)!r}."
            )
    if b_env.get("env_vars") != a_env.get("env_vars"):
        warnings.append("Recorded environment variables differ between baseline and after.")

    if baseline.get("warmup_runs") != after.get("warmup_runs"):
        warnings.append(
            f"warmup_runs differs: baseline={baseline.get('warmup_runs')} vs after={after.get('warmup_runs')}."
        )

    return errors, warnings


def compare_artifacts(
    baseline: dict[str, Any],
    after: dict[str, Any],
    primary: str,
    threshold_pct: float = 3.0,
    guardrails: list[tuple[str, float]] | None = None,
    min_runs: int = 3,
    max_cv_pct: float = 15.0,
    bootstrap_iters: int = 2000,
    allow_env_mismatch: bool = False,
    allow_low_samples: bool = False,
) -> dict[str, Any]:
    guardrails = guardrails or []
    comp_errors, comp_warnings = check_comparability(baseline, after, primary)

    b_metrics = baseline.get("metrics", {})
    a_metrics = after.get("metrics", {})
    shared = sorted(set(b_metrics.keys()) & set(a_metrics.keys()))

    metric_results: dict[str, dict[str, Any]] = {}
    for name in shared:
        if b_metrics[name].get("direction") == a_metrics[name].get("direction"):
            metric_results[name] = analyze_metric(name, b_metrics[name], a_metrics[name], bootstrap_iters)

    guardrail_results: list[dict[str, Any]] = []
    guardrail_breaches: list[str] = []
    for g_name, max_reg in guardrails:
        if g_name not in metric_results:
            comp_warnings.append(f"Guardrail metric '{g_name}' missing from shared metrics.")
            guardrail_results.append(
                {
                    "metric": g_name,
                    "max_regression_pct": max_reg,
                    "status": "missing",
                }
            )
            continue
        m = metric_results[g_name]
        regression_pct = -m["improvement_pct"]
        breached = regression_pct > max_reg and (
            m["ci95_high_pct"] < 0.0 or regression_pct > m["combined_noise_pct"]
        )
        status = "regressed" if breached else "ok"
        if breached:
            guardrail_breaches.append(
                f"Guardrail '{g_name}' regressed by {regression_pct:.2f}% (allowed <= {max_reg:.2f}%)."
            )
        guardrail_results.append(
            {
                "metric": g_name,
                "max_regression_pct": max_reg,
                "regression_pct": round(regression_pct, 4),
                "combined_noise_pct": m["combined_noise_pct"],
                "ci95_low_pct": m["ci95_low_pct"],
                "ci95_high_pct": m["ci95_high_pct"],
                "status": status,
            }
        )

    reasons: list[str] = []
    verdict = "not-proven"

    if comp_errors and not allow_env_mismatch:
        verdict = "not-proven"
        reasons.extend(f"comparability_error: {err}" for err in comp_errors)
    elif primary not in metric_results:
        verdict = "not-proven"
        reasons.append(f"Primary metric '{primary}' could not be analyzed.")
    else:
        p = metric_results[primary]
        low_samples = p["baseline_count"] < min_runs or p["after_count"] < min_runs
        high_noise = p["baseline_cv_pct"] > max_cv_pct or p["after_cv_pct"] > max_cv_pct
        if high_noise:
            comp_warnings.append(
                f"Primary metric '{primary}' has high CV% (baseline={p['baseline_cv_pct']:.2f}%, "
                f"after={p['after_cv_pct']:.2f}%, limit={max_cv_pct:.2f}%)."
            )

        if low_samples and not allow_low_samples:
            verdict = "not-proven"
            reasons.append(
                f"insufficient_samples: baseline={p['baseline_count']}, after={p['after_count']} (min={min_runs})."
            )
        elif p["statistically_regressed"]:
            verdict = "regressed"
            reasons.append(
                f"Primary metric '{primary}' regressed by {-p['improvement_pct']:.2f}% "
                f"(95% CI [{p['ci95_low_pct']:.2f}%, {p['ci95_high_pct']:.2f}%], noise={p['combined_noise_pct']:.2f}%)."
            )
        elif guardrail_breaches:
            verdict = "regressed"
            reasons.extend(guardrail_breaches)
        elif p["statistically_improved"] and p["improvement_pct"] >= threshold_pct:
            if high_noise:
                verdict = "not-proven"
                reasons.append(
                    f"high_noise: CV% exceeded {max_cv_pct:.2f}% despite median change +{p['improvement_pct']:.2f}%."
                )
            else:
                verdict = "success"
                reasons.append(
                    f"Primary metric '{primary}' improved by +{p['improvement_pct']:.2f}% "
                    f"(threshold >= {threshold_pct:.2f}%, 95% CI [{p['ci95_low_pct']:.2f}%, {p['ci95_high_pct']:.2f}%], "
                    f"noise={p['combined_noise_pct']:.2f}%)."
                )
        elif p["statistically_improved"] and p["improvement_pct"] < threshold_pct:
            verdict = "not-proven"
            reasons.append(
                f"below_threshold: primary metric '{primary}' improved by +{p['improvement_pct']:.2f}% "
                f"but target threshold is >= {threshold_pct:.2f}%."
            )
        else:
            verdict = "not-proven"
            reasons.append(
                f"within_noise: primary metric '{primary}' change {p['improvement_pct']:+.2f}% "
                f"(95% CI [{p['ci95_low_pct']:.2f}%, {p['ci95_high_pct']:.2f}%], noise={p['combined_noise_pct']:.2f}%)."
            )

    return {
        "schema_version": 1,
        "verdict": verdict,
        "primary_metric": primary,
        "threshold_pct": threshold_pct,
        "min_runs": min_runs,
        "max_cv_pct": max_cv_pct,
        "reasons": reasons,
        "comparability_errors": comp_errors,
        "comparability_warnings": comp_warnings,
        "metrics": metric_results,
        "guardrails": guardrail_results,
        "baseline_git_head": baseline.get("git", {}).get("head"),
        "after_git_head": after.get("git", {}).get("head"),
    }


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "## Benchmark 对比汇总",
        "",
        f"- 结论判定：`{result['verdict']}`",
        f"- 主指标：`{result['primary_metric']}`（达标阈值：`>= {result['threshold_pct']:.2f}%`）",
        "",
        "| 指标 | 方向 | Baseline Median | After Median | 改善率 | 95% CI | 组合波动 | CV% (B/A) |",
        "| --- | --- | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    for name, m in result["metrics"].items():
        tag = f"**{name}**" if name == result["primary_metric"] else name
        lines.append(
            f"| {tag} | {m['direction']} | {m['baseline_median']:.4f} | {m['after_median']:.4f} | "
            f"{m['improvement_pct']:+.2f}% | [{m['ci95_low_pct']:+.2f}%, {m['ci95_high_pct']:+.2f}%] | "
            f"{m['combined_noise_pct']:.2f}% | {m['baseline_cv_pct']:.2f}% / {m['after_cv_pct']:.2f}% |"
        )
    if result["reasons"]:
        lines.extend(["", "### 判定理由", ""])
        for reason in result["reasons"]:
            lines.append(f"- {reason}")
    if result["comparability_warnings"]:
        lines.extend(["", "### 可比性提示", ""])
        for warn in result["comparability_warnings"]:
            lines.append(f"- {warn}")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare baseline.json and after.json benchmark outputs with statistical noise checks."
    )
    parser.add_argument("--baseline", required=True, help="Path to baseline JSON from run_bench.py.")
    parser.add_argument("--after", required=True, help="Path to after JSON from run_bench.py.")
    parser.add_argument(
        "--primary",
        default=None,
        help="Primary metric name (auto-selected when exactly one shared metric exists).",
    )
    parser.add_argument(
        "--threshold-pct",
        type=float,
        default=3.0,
        help="Minimum median relative improvement %% required for success (default: 3.0).",
    )
    parser.add_argument(
        "--guardrail",
        action="append",
        default=[],
        help="Guardrail spec METRIC[:MAX_REGRESSION_PCT] (repeatable; default max regression 5.0%%).",
    )
    parser.add_argument("--min-runs", type=int, default=3, help="Minimum sample count per side (default: 3).")
    parser.add_argument(
        "--max-cv-pct",
        type=float,
        default=15.0,
        help="Maximum acceptable CV%% before flagging high noise (default: 15.0).",
    )
    parser.add_argument(
        "--bootstrap-iters",
        type=int,
        default=2000,
        help="Deterministic bootstrap iterations for 95%% CI (default: 2000).",
    )
    parser.add_argument(
        "--allow-env-mismatch",
        action="store_true",
        help="Do not block verdict on comparability errors (warnings are still recorded).",
    )
    parser.add_argument(
        "--allow-low-samples",
        action="store_true",
        help="Allow verdict evaluation when sample count is below --min-runs.",
    )
    parser.add_argument("--output", default=None, help="Optional path to write comparison JSON.")
    parser.add_argument("--markdown-out", default=None, help="Optional path to write Markdown table.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        after = json.loads(Path(args.after).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error reading benchmark JSON: {exc}", file=sys.stderr)
        return 1

    b_metrics = baseline.get("metrics", {})
    a_metrics = after.get("metrics", {})
    shared = sorted(set(b_metrics.keys()) & set(a_metrics.keys()))

    primary = args.primary
    if not primary:
        if len(shared) == 1:
            primary = shared[0]
        else:
            print(
                f"Error: --primary is required when shared metrics count != 1 (found: {shared}).",
                file=sys.stderr,
            )
            return 1

    try:
        guardrails = [parse_guardrail(g) for g in args.guardrail]
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    result = compare_artifacts(
        baseline=baseline,
        after=after,
        primary=primary,
        threshold_pct=args.threshold_pct,
        guardrails=guardrails,
        min_runs=args.min_runs,
        max_cv_pct=args.max_cv_pct,
        bootstrap_iters=args.bootstrap_iters,
        allow_env_mismatch=args.allow_env_mismatch,
        allow_low_samples=args.allow_low_samples,
    )

    if args.output:
        out_path = Path(args.output).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    md = render_markdown(result)
    if args.markdown_out:
        md_path = Path(args.markdown_out).resolve()
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(md, encoding="utf-8")

    print(json.dumps(result, indent=2, ensure_ascii=False))

    verdict = result["verdict"]
    if verdict == "success":
        return 0
    if verdict == "not-proven":
        return 2
    if verdict == "regressed":
        return 3
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
