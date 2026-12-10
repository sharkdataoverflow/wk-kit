"""Unit tests for perf engines: compare_perf.py and run_bench.py."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from wk_kit.engines.perf import compare_perf, run_bench


def _make_artifact(
    samples: list[float],
    *,
    direction: str = "lower",
    command: str = "./bench",
    build_mode: str = "release",
    workload: str = "default",
    extra_metrics: dict[str, dict[str, object]] | None = None,
    env: dict[str, object] | None = None,
) -> dict[str, object]:
    metrics: dict[str, object] = {
        "latency_ms": run_bench.summarize_samples(samples, direction, "regex:lat=([0-9.]+)"),
    }
    if extra_metrics:
        metrics.update(extra_metrics)
    return {
        "schema_version": 1,
        "command": command,
        "cwd": "/repo",
        "build_mode": build_mode,
        "workload": workload,
        "warmup_runs": 1,
        "environment": env
        or {
            "os": "Linux",
            "machine": "x86_64",
            "cpu_count": 8,
            "cpu_model": "TestCPU",
            "cpu_governor": "performance",
            "env_vars": {},
        },
        "git": {"head": "abc1234"},
        "metrics": metrics,
    }


class RunBenchUnitTest(unittest.TestCase):
    def test_parse_metric_spec_variants_and_errors(self) -> None:
        self.assertEqual(run_bench.parse_metric_spec("wall_ms:lower:wall_ms")["kind"], "wall_ms")
        self.assertEqual(run_bench.parse_metric_spec("p99:LOWER:regex:P99=([0-9.]+)")["kind"], "regex")
        self.assertEqual(run_bench.parse_metric_spec("rps:higher:regex_last:rps=([0-9.]+)")["kind"], "regex_last")
        self.assertEqual(run_bench.parse_metric_spec("avg:lower:json:stats.avg_ms")["kind"], "json")
        jf = run_bench.parse_metric_spec("mem:lower:json_file:out/res.json:mem.rss_mb")
        self.assertEqual(jf["kind"], "json_file")
        self.assertEqual(jf["file"], "out/res.json")
        self.assertEqual(jf["expr"], "mem.rss_mb")

        for bad in (
            "missing_colons",
            "bad name!:lower:wall_ms",
            "m:sideways:wall_ms",
            "m:lower:regex:",
            "m:lower:regex_last:",
            "m:lower:json:",
            "m:lower:json_file:no_dot_path",
            "m:lower:unknown:foo",
        ):
            with self.assertRaises(ValueError, msg=f"expected error for {bad!r}"):
                run_bench.parse_metric_spec(bad)

    def test_extract_metric_value_and_json_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            spec_wall = run_bench.parse_metric_spec("w:lower:wall_ms")
            self.assertEqual(run_bench.extract_metric_value(spec_wall, "", "", 12.5, cwd), 12.5)

            spec_re = run_bench.parse_metric_spec("ops:higher:regex:ops=([0-9,]+)")
            spec_re_last = run_bench.parse_metric_spec("ops:higher:regex_last:ops=([0-9,]+)")
            out = "ops=1,000\nops=2,500\n"
            self.assertEqual(run_bench.extract_metric_value(spec_re, out, "", 0.0, cwd), 1000.0)
            self.assertEqual(run_bench.extract_metric_value(spec_re_last, out, "", 0.0, cwd), 2500.0)

            spec_json = run_bench.parse_metric_spec("v:lower:json:items.1.ms")
            payload = json.dumps({"items": [{"ms": 10}, {"ms": 20.5}]})
            self.assertEqual(run_bench.extract_metric_value(spec_json, payload, "", 0.0, cwd), 20.5)

            (cwd / "metrics.json").write_text(json.dumps({"nested": {"val": 42}}), encoding="utf-8")
            spec_jf = run_bench.parse_metric_spec("v:higher:json_file:metrics.json:nested.val")
            self.assertEqual(run_bench.extract_metric_value(spec_jf, "", "", 0.0, cwd), 42.0)

            # Error paths: regex miss, bad json, bool/non-numeric, out of range, missing file
            with self.assertRaises(ValueError):
                run_bench.extract_metric_value(spec_re, "no match", "", 0.0, cwd)
            with self.assertRaises(ValueError):
                run_bench.extract_metric_value(spec_json, "not-json", "", 0.0, cwd)
            with self.assertRaises(ValueError):
                run_bench.extract_json_path({"flag": True}, "flag")
            with self.assertRaises(ValueError):
                run_bench.extract_json_path({"items": [1]}, "items.5")
            with self.assertRaises(ValueError):
                run_bench.extract_metric_value(
                    run_bench.parse_metric_spec("v:lower:json_file:missing.json:a"), "", "", 0.0, cwd
                )

    def test_summarize_samples_and_percentile(self) -> None:
        with self.assertRaises(ValueError):
            run_bench.summarize_samples([], "lower", "wall_ms")

        single = run_bench.summarize_samples([10.0], "lower", "wall_ms")
        self.assertEqual(single["count"], 1)
        self.assertEqual(single["stddev"], 0.0)
        self.assertEqual(single["iqr"], 0.0)

        multi = run_bench.summarize_samples([10.0, 20.0, 30.0, 40.0, 50.0], "lower", "wall_ms")
        self.assertEqual(multi["median"], 30.0)
        self.assertEqual(multi["mean"], 30.0)
        self.assertEqual(multi["q1"], 20.0)
        self.assertEqual(multi["q3"], 40.0)
        self.assertEqual(multi["iqr"], 20.0)
        self.assertGreater(multi["cv_pct"], 0.0)


class ComparePerfUnitTest(unittest.TestCase):
    def test_parse_guardrail(self) -> None:
        self.assertEqual(compare_perf.parse_guardrail("rss_mb"), ("rss_mb", 5.0))
        self.assertEqual(compare_perf.parse_guardrail("rss_mb:2.5"), ("rss_mb", 2.5))
        with self.assertRaises(ValueError):
            compare_perf.parse_guardrail(":5.0")
        with self.assertRaises(ValueError):
            compare_perf.parse_guardrail("rss_mb:-1.0")

    def test_relative_improvement_and_bootstrap_ci_determinism(self) -> None:
        self.assertAlmostEqual(compare_perf.relative_improvement_pct(100.0, 80.0, "lower"), 20.0)
        self.assertAlmostEqual(compare_perf.relative_improvement_pct(100.0, 120.0, "higher"), 20.0)
        self.assertEqual(compare_perf.relative_improvement_pct(0.0, 0.0, "lower"), 0.0)
        self.assertEqual(compare_perf.relative_improvement_pct(0.0, 1.0, "higher"), 100.0)
        self.assertEqual(compare_perf.relative_improvement_pct(0.0, 1.0, "lower"), -100.0)

        self.assertEqual(compare_perf.bootstrap_median_improvement_ci([], [1.0], "lower"), (0.0, 0.0))
        self.assertEqual(compare_perf.bootstrap_median_improvement_ci([100.0], [80.0], "lower"), (20.0, 20.0))

        ci1 = compare_perf.bootstrap_median_improvement_ci(
            [100.0, 101.0, 99.5, 100.5, 100.2],
            [80.0, 80.5, 79.8, 80.2, 80.1],
            "lower",
            iterations=500,
            seed=42,
        )
        ci2 = compare_perf.bootstrap_median_improvement_ci(
            [100.0, 101.0, 99.5, 100.5, 100.2],
            [80.0, 80.5, 79.8, 80.2, 80.1],
            "lower",
            iterations=500,
            seed=42,
        )
        self.assertEqual(ci1, ci2)
        self.assertGreater(ci1[0], 15.0)
        self.assertLessEqual(ci1[0], ci1[1])

    def test_check_comparability_errors_and_warnings(self) -> None:
        base = _make_artifact([100.0, 100.0, 100.0], build_mode="debug")
        after = _make_artifact(
            [80.0, 80.0, 80.0],
            command="./other",
            build_mode="release",
            workload="large",
            env={"os": "Darwin", "machine": "arm64", "cpu_count": 4, "cpu_model": "M", "cpu_governor": "n/a", "env_vars": {}},
        )
        errors, warnings = compare_perf.check_comparability(base, after, "latency_ms")
        self.assertTrue(any("command differs" in e for e in errors))
        self.assertTrue(any("build_mode differs" in e for e in errors))
        self.assertTrue(any("workload differs" in e for e in errors))
        self.assertTrue(any("Debug build_mode" in e for e in errors))
        self.assertTrue(any("Environment 'os' differs" in w for w in warnings))

    def test_compare_artifacts_verdicts(self) -> None:
        base = _make_artifact([100.0, 101.0, 99.5, 100.2, 100.1])
        fast = _make_artifact([80.0, 80.2, 79.9, 80.1, 80.3])
        slow = _make_artifact([120.0, 121.0, 119.5, 120.2, 120.4])
        small_gain = _make_artifact([98.5, 98.6, 98.4, 98.5, 98.7])

        res_ok = compare_perf.compare_artifacts(base, fast, primary="latency_ms", threshold_pct=5.0, bootstrap_iters=400)
        self.assertEqual(res_ok["verdict"], "success")

        res_reg = compare_perf.compare_artifacts(base, slow, primary="latency_ms", threshold_pct=3.0, bootstrap_iters=400)
        self.assertEqual(res_reg["verdict"], "regressed")

        res_below = compare_perf.compare_artifacts(base, small_gain, primary="latency_ms", threshold_pct=5.0, bootstrap_iters=400)
        self.assertEqual(res_below["verdict"], "not-proven")
        self.assertTrue(any("below_threshold" in r for r in res_below["reasons"]))

        # Insufficient samples
        low_base = _make_artifact([100.0, 100.0])
        low_fast = _make_artifact([80.0, 80.0])
        res_low = compare_perf.compare_artifacts(low_base, low_fast, primary="latency_ms", min_runs=3, bootstrap_iters=200)
        self.assertEqual(res_low["verdict"], "not-proven")
        self.assertTrue(any("insufficient_samples" in r for r in res_low["reasons"]))

        # Guardrail breach flips primary improvement into regressed
        base_g = _make_artifact(
            [100.0, 100.5, 99.8, 100.1, 100.2],
            extra_metrics={"rss_mb": run_bench.summarize_samples([100.0, 100.0, 101.0, 99.5, 100.2], "lower", "json:rss")},
        )
        after_g = _make_artifact(
            [80.0, 80.2, 79.9, 80.1, 80.0],
            extra_metrics={"rss_mb": run_bench.summarize_samples([130.0, 131.0, 129.5, 130.2, 130.1], "lower", "json:rss")},
        )
        res_g = compare_perf.compare_artifacts(
            base_g, after_g, primary="latency_ms", guardrails=[("rss_mb", 5.0)], bootstrap_iters=400
        )
        self.assertEqual(res_g["verdict"], "regressed")
        self.assertEqual(res_g["guardrails"][0]["status"], "regressed")


if __name__ == "__main__":
    unittest.main()
