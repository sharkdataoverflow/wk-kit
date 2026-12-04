#!/usr/bin/env python3
"""Compare analyzer-findings.json against a recorded false-positive baseline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Optional


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Partition analyzer findings into new, unchanged, and resolved against a baseline."
    )
    parser.add_argument(
        "--findings",
        required=True,
        help="Path to analyzer-findings.json produced by run_static_analysis.py",
    )
    parser.add_argument(
        "--baseline",
        required=True,
        help="Path to false-positives baseline JSON",
    )
    parser.add_argument(
        "--output",
        help="Optional output JSON file path (also prints JSON to stdout)",
    )
    return parser.parse_args(argv)


def load_findings(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("findings"), list):
        return data["findings"]
    if isinstance(data, list):
        return data
    raise ValueError("findings JSON must be a list or an object with a 'findings' array")


def load_baseline(path: Path) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        raw_entries = data
    elif isinstance(data, dict):
        if isinstance(data.get("entries"), list):
            raw_entries = data["entries"]
        elif isinstance(data.get("false_positives"), list):
            raw_entries = data["false_positives"]
        else:
            raise ValueError(
                "baseline JSON object must contain an 'entries' or 'false_positives' array"
            )
    else:
        raise ValueError("baseline JSON must be a list or an object")

    index: dict[str, dict[str, Any]] = {}
    for idx, entry in enumerate(raw_entries):
        if not isinstance(entry, dict):
            raise ValueError(f"baseline entry #{idx} must be a JSON object")
        fps: list[str] = []
        if isinstance(entry.get("fingerprint"), str) and entry["fingerprint"].strip():
            fps.append(entry["fingerprint"].strip())
        if isinstance(entry.get("fingerprints"), list):
            for fp in entry["fingerprints"]:
                if isinstance(fp, str) and fp.strip():
                    fps.append(fp.strip())
        if not fps:
            raise ValueError(f"baseline entry #{idx} missing 'fingerprint' or 'fingerprints'")
        for fp in fps:
            index[fp] = {
                "fingerprint": fp,
                "check": entry.get("check", ""),
                "file": entry.get("file", ""),
                "verdict": entry.get("verdict", entry.get("category", "false_positive")),
                "reason": entry.get("reason", ""),
            }
    return index


def compare(
    findings: list[dict[str, Any]], baseline_index: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    new_items: list[dict[str, Any]] = []
    unchanged_items: list[dict[str, Any]] = []
    matched_fps: set[str] = set()

    for finding in findings:
        fp = finding.get("fingerprint")
        if isinstance(fp, str) and fp in baseline_index:
            matched_fps.add(fp)
            base_entry = baseline_index[fp]
            enriched = dict(finding)
            enriched["baseline_verdict"] = base_entry["verdict"]
            enriched["baseline_reason"] = base_entry["reason"]
            unchanged_items.append(enriched)
        else:
            new_items.append(finding)

    resolved_items = [
        baseline_index[fp]
        for fp in sorted(baseline_index.keys())
        if fp not in matched_fps
    ]

    return {
        "schema_version": 1,
        "counts": {
            "total_findings": len(findings),
            "new": len(new_items),
            "unchanged": len(unchanged_items),
            "resolved": len(resolved_items),
        },
        "new": new_items,
        "unchanged": unchanged_items,
        "resolved": resolved_items,
    }


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    findings_path = Path(args.findings).expanduser().resolve()
    baseline_path = Path(args.baseline).expanduser().resolve()

    if not findings_path.is_file():
        print(f"findings file does not exist: {findings_path}", file=sys.stderr)
        return 2
    if not baseline_path.is_file():
        print(f"baseline file does not exist: {baseline_path}", file=sys.stderr)
        return 2

    try:
        findings = load_findings(findings_path)
        baseline_index = load_baseline(baseline_path)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"invalid input JSON: {error}", file=sys.stderr)
        return 2

    diff = compare(findings, baseline_index)
    rendered = json.dumps(diff, indent=2) + "\n"
    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
