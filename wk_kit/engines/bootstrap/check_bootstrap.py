#!/usr/bin/env python3
"""Deterministic post-bootstrap verification for project-bootstrap-from-agents."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = PACKAGE_ROOT / "templates" / "bootstrap"

REQUIRED_INDEX_KEYS = (
    "schema_version",
    "repo",
    "docs",
    "validation",
    "agent",
    "task_types",
)

REQUIRED_GATE_IDS = (
    "smallest-change",
    "reuse-first",
    "zh-commit",
    "governance-sync",
    "plan-commit-approval",
    "local-ignore",
)

PLACEHOLDER_PATTERNS = (
    "REPLACE_ME",
    "Describe the repository",
    "Document the main runtime flow",
    "`cmd/` or equivalent",
    "`core/` or equivalent",
    "TODO: link `docs/agents/",
    "TODO: record the verified command when .clang-format is present",
    "<!-- snippet:",
)

CANONICAL_TODOS = {
    "confirm validation command",
    "confirm agent tool surfaces",
    "confirm eval or trace workflow",
    "confirm issue-tracker workflow",
    "confirm architectural rules",
    "list observed top-level modules",
}

CPP_ROOT_MARKERS = ("CMakeLists.txt", "meson.build")
CPP_EXTENSIONS = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}
CPP_SCAN_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    "build",
    ".venv",
    "venv",
    "docs",
}

GATE_ANCHOR_RE = re.compile(r"<!--\s*gate:([a-z0-9-]+)\s*-->")
MARKDOWN_LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
TODO_RE = re.compile(r"TODO:\s*([^\n\"`]+)")
DOXYGEN_RE = re.compile(r"\bdoxygen\b", re.IGNORECASE)
CPP_FRIEND_RE = re.compile(r"\bfriend\b[^.\n]*\btest\b|\bfriend-based\s+test\b", re.IGNORECASE)


@dataclass
class CheckResult:
    level: str
    check_id: str
    path: str
    message: str


def load_manifest_lines(path: Path) -> list[str]:
    lines: list[str] = []
    for raw in path.read_text("utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    return lines


def load_governed_files() -> list[str]:
    return [line.split()[1] for line in load_manifest_lines(ASSETS_DIR / "files.manifest")]


def load_ignore_patterns() -> list[str]:
    return load_manifest_lines(ASSETS_DIR / "gitignore.manifest")


def load_expected_schema_version() -> int:
    template_path = ASSETS_DIR / "docs" / "generated" / "repo-index.json"
    data = json.loads(template_path.read_text("utf-8"))
    return int(data.get("schema_version", 2))


def normalize_ignore_pattern(pattern: str) -> str:
    return pattern.strip().lstrip("/").rstrip("/")


def detect_cpp_repo(target_dir: Path) -> bool:
    for marker in CPP_ROOT_MARKERS:
        if (target_dir / marker).is_file():
            return True

    base_depth = len(target_dir.parts)
    for root, dirs, files in os.walk(target_dir):
        root_path = Path(root)
        depth = len(root_path.parts) - base_depth
        dirs[:] = [d for d in dirs if d not in CPP_SCAN_SKIP_DIRS and not d.startswith(".")]
        if depth >= 3:
            dirs[:] = []
        for name in files:
            if Path(name).suffix.lower() in CPP_EXTENSIONS:
                return True
    return False


def strip_code_spans(markdown: str) -> str:
    lines: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        lines.append(re.sub(r"`[^`]*`", "", line))
    return "\n".join(lines)


def check_c01_files_exist(target_dir: Path, governed_files: list[str]) -> list[CheckResult]:
    results: list[CheckResult] = []
    missing_or_invalid = False
    for rel in governed_files:
        path = target_dir / rel
        if path.is_symlink():
            if path.is_file():
                results.append(
                    CheckResult(
                        "WARN",
                        "C01",
                        rel,
                        f"governed file is a symlink -> {os.readlink(path)}",
                    )
                )
            else:
                missing_or_invalid = True
                results.append(CheckResult("FAIL", "C01", rel, "broken symlink"))
        elif not path.is_file():
            missing_or_invalid = True
            results.append(CheckResult("FAIL", "C01", rel, "missing governed file"))

    if not missing_or_invalid:
        results.append(
            CheckResult("PASS", "C01", "-", f"all {len(governed_files)} governed files exist")
        )
    return results


def check_c02_repo_index(
    target_dir: Path, expected_schema_version: int
) -> tuple[list[CheckResult], dict | None]:
    rel = "docs/generated/repo-index.json"
    path = target_dir / rel
    if not path.is_file():
        return [CheckResult("FAIL", "C02", rel, "cannot validate missing repo-index.json")], None

    try:
        data = json.loads(path.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        return [CheckResult("FAIL", "C02", rel, f"invalid JSON: {exc}")], None

    if not isinstance(data, dict):
        return [CheckResult("FAIL", "C02", rel, "root JSON value must be an object")], None

    results: list[CheckResult] = []
    missing_keys = [k for k in REQUIRED_INDEX_KEYS if k not in data]
    if missing_keys:
        results.append(
            CheckResult("FAIL", "C02", rel, f"missing required keys: {', '.join(missing_keys)}")
        )
    elif data.get("schema_version") != expected_schema_version:
        results.append(
            CheckResult(
                "FAIL",
                "C02",
                rel,
                f"schema_version={data.get('schema_version')!r}, expected {expected_schema_version}",
            )
        )
    else:
        results.append(
            CheckResult("PASS", "C02", rel, f"valid JSON with schema_version={expected_schema_version}")
        )
    return results, data


def check_c03_placeholders(target_dir: Path, governed_files: list[str]) -> list[CheckResult]:
    results: list[CheckResult] = []
    for rel in governed_files:
        path = target_dir / rel
        if not path.is_file():
            continue
        text = path.read_text("utf-8")
        for token in PLACEHOLDER_PATTERNS:
            if token in text:
                results.append(
                    CheckResult("FAIL", "C03", rel, f"residual template placeholder: {token}")
                )
    if not results:
        results.append(CheckResult("PASS", "C03", "-", "no residual template placeholders"))
    return results


def check_c04_cpp_rules(
    target_dir: Path, governed_files: list[str], is_cpp: bool
) -> list[CheckResult]:
    results: list[CheckResult] = []
    if not is_cpp:
        for rel in governed_files:
            path = target_dir / rel
            if not path.is_file():
                continue
            text = path.read_text("utf-8")
            if DOXYGEN_RE.search(text):
                results.append(
                    CheckResult("FAIL", "C04", rel, "Doxygen content found in non-C/C++ repo")
                )
            if CPP_FRIEND_RE.search(text):
                results.append(
                    CheckResult(
                        "FAIL", "C04", rel, "C++ friend test-access clause found in non-C/C++ repo"
                    )
                )
            for gate_id in GATE_ANCHOR_RE.findall(text):
                if gate_id.startswith("cpp-"):
                    results.append(
                        CheckResult(
                            "FAIL",
                            "C04",
                            rel,
                            f"C++ gate anchor gate:{gate_id} found in non-C/C++ repo",
                        )
                    )
        if not results:
            results.append(CheckResult("PASS", "C04", "-", "no C/C++ residue in non-C/C++ repo"))
        return results

    agents_path = target_dir / "AGENTS.md"
    if not agents_path.is_file():
        return [CheckResult("FAIL", "C04", "AGENTS.md", "missing AGENTS.md for C/C++ gate check")]
    anchors = GATE_ANCHOR_RE.findall(agents_path.read_text("utf-8"))
    if "cpp-test-access" not in anchors:
        results.append(
            CheckResult(
                "FAIL",
                "C04",
                "AGENTS.md",
                "C/C++ repo is missing required gate anchor <!-- gate:cpp-test-access -->",
            )
        )
    else:
        results.append(CheckResult("PASS", "C04", "AGENTS.md", "C/C++ test-access gate present"))
    return results


def check_c05_clang_format(
    target_dir: Path, governed_files: list[str], index_data: dict | None
) -> list[CheckResult]:
    has_clang_format = (target_dir / ".clang-format").is_file()
    results: list[CheckResult] = []

    if not has_clang_format:
        for rel in governed_files:
            path = target_dir / rel
            if not path.is_file():
                continue
            anchors = GATE_ANCHOR_RE.findall(path.read_text("utf-8"))
            if "clang-format" in anchors:
                results.append(
                    CheckResult(
                        "FAIL",
                        "C05",
                        rel,
                        "gate:clang-format anchor present without root .clang-format",
                    )
                )
        if not results:
            results.append(
                CheckResult("PASS", "C05", "-", "no stray clang-format gate without .clang-format")
            )
        return results

    agents_path = target_dir / "AGENTS.md"
    if not agents_path.is_file():
        results.append(
            CheckResult("FAIL", "C05", "AGENTS.md", "missing AGENTS.md for clang-format gate check")
        )
    else:
        anchors = GATE_ANCHOR_RE.findall(agents_path.read_text("utf-8"))
        count = anchors.count("clang-format")
        if count == 0:
            results.append(
                CheckResult(
                    "FAIL",
                    "C05",
                    "AGENTS.md",
                    "root .clang-format exists but <!-- gate:clang-format --> is missing",
                )
            )
        elif count > 1:
            results.append(
                CheckResult(
                    "FAIL",
                    "C05",
                    "AGENTS.md",
                    f"duplicate <!-- gate:clang-format --> anchor ({count} occurrences)",
                )
            )

    if index_data is not None:
        fmt_cmd = index_data.get("agent", {}).get("commit_gate", {}).get("pre_commit_formatting")
        if not isinstance(fmt_cmd, str) or not fmt_cmd.strip() or "TODO" in fmt_cmd:
            results.append(
                CheckResult(
                    "FAIL",
                    "C05",
                    "docs/generated/repo-index.json",
                    "root .clang-format exists but agent.commit_gate.pre_commit_formatting is empty or TODO",
                )
            )

    if not results:
        results.append(
            CheckResult(
                "PASS",
                "C05",
                "AGENTS.md",
                "clang-format gate anchor and repo-index formatting command verified",
            )
        )
    return results


def check_c06_required_gates(target_dir: Path) -> list[CheckResult]:
    agents_path = target_dir / "AGENTS.md"
    if not agents_path.is_file():
        return [CheckResult("FAIL", "C06", "AGENTS.md", "missing AGENTS.md for gate anchor check")]

    anchors = GATE_ANCHOR_RE.findall(agents_path.read_text("utf-8"))
    counts: dict[str, int] = {}
    for gate_id in anchors:
        counts[gate_id] = counts.get(gate_id, 0) + 1

    results: list[CheckResult] = []
    for gate_id in REQUIRED_GATE_IDS:
        count = counts.get(gate_id, 0)
        if count == 0:
            results.append(
                CheckResult(
                    "FAIL", "C06", "AGENTS.md", f"missing required gate anchor <!-- gate:{gate_id} -->"
                )
            )
        elif count > 1:
            results.append(
                CheckResult(
                    "FAIL",
                    "C06",
                    "AGENTS.md",
                    f"duplicate gate anchor <!-- gate:{gate_id} --> ({count} occurrences)",
                )
            )

    for gate_id, count in sorted(counts.items()):
        if gate_id not in REQUIRED_GATE_IDS and count > 1:
            results.append(
                CheckResult(
                    "FAIL",
                    "C06",
                    "AGENTS.md",
                    f"duplicate gate anchor <!-- gate:{gate_id} --> ({count} occurrences)",
                )
            )

    if not results:
        results.append(
            CheckResult(
                "PASS",
                "C06",
                "AGENTS.md",
                f"all {len(REQUIRED_GATE_IDS)} required gate anchors present exactly once",
            )
        )
    return results


def is_git_worktree(target_dir: Path) -> bool:
    if shutil.which("git") is None:
        return False
    proc = subprocess.run(
        ["git", "-C", str(target_dir), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def check_c07_ignore_rules(
    target_dir: Path, governed_files: list[str], ignore_patterns: list[str]
) -> list[CheckResult]:
    results: list[CheckResult] = []
    if is_git_worktree(target_dir):
        for pat in ignore_patterns:
            root = normalize_ignore_pattern(pat)
            sample = f"{root}/active/sample.md" if root == "docs/exec-plans" else f"{root}/sample.md"
            proc = subprocess.run(
                ["git", "-C", str(target_dir), "check-ignore", "-v", "--no-index", "--", sample],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                results.append(
                    CheckResult("FAIL", "C07", ".gitignore", f"local path is not ignored: {sample}")
                )

        for rel in governed_files:
            proc = subprocess.run(
                ["git", "-C", str(target_dir), "check-ignore", "-v", "--no-index", "--", rel],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode == 0:
                first_line = proc.stdout.splitlines()[0] if proc.stdout.splitlines() else ""
                rule_desc = first_line.split("\t", 1)[0]
                results.append(
                    CheckResult(
                        "FAIL",
                        "C07",
                        rel,
                        f"governed file is ignored by {rule_desc}",
                    )
                )

        if not results:
            results.append(
                CheckResult(
                    "PASS",
                    "C07",
                    ".gitignore",
                    "local plan/report dirs ignored and all governed files trackable",
                )
            )
        return results

    gitignore_path = target_dir / ".gitignore"
    results.append(
        CheckResult(
            "WARN",
            "C07",
            ".gitignore",
            "git unavailable or not a git worktree; fell back to static .gitignore check",
        )
    )
    if not gitignore_path.is_file():
        results.append(CheckResult("FAIL", "C07", ".gitignore", "missing .gitignore"))
        return results

    present: set[str] = set()
    for raw in gitignore_path.read_text("utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        present.add(normalize_ignore_pattern(line))

    missing = [pat for pat in ignore_patterns if normalize_ignore_pattern(pat) not in present]
    if missing:
        results.append(
            CheckResult(
                "FAIL", "C07", ".gitignore", f"missing local ignore patterns: {', '.join(missing)}"
            )
        )
    else:
        results.append(
            CheckResult("PASS", "C07", ".gitignore", "static .gitignore check matched local patterns")
        )
    return results


def check_c08_relative_links(
    target_dir: Path, governed_files: list[str], ignore_patterns: list[str]
) -> list[CheckResult]:
    ignored_roots = tuple(normalize_ignore_pattern(p) for p in ignore_patterns)
    results: list[CheckResult] = []

    for rel in governed_files:
        if not rel.endswith(".md"):
            continue
        path = target_dir / rel
        if not path.is_file():
            continue
        body = strip_code_spans(path.read_text("utf-8"))
        for raw_target in MARKDOWN_LINK_RE.findall(body):
            link = raw_target.strip().split()[0]
            if not link or link.startswith(("#", "http://", "https://", "mailto:")):
                continue
            link = link.split("#", 1)[0].split("?", 1)[0]
            if not link:
                continue
            resolved = (path.parent / link).resolve()
            try:
                rel_to_repo = resolved.relative_to(target_dir.resolve()).as_posix()
            except ValueError:
                rel_to_repo = ""
            if any(
                rel_to_repo == root or rel_to_repo.startswith(f"{root}/")
                for root in ignored_roots
            ):
                continue
            if not resolved.exists():
                results.append(
                    CheckResult("WARN", "C08", rel, f"broken relative link: {raw_target}")
                )

    if not results:
        results.append(CheckResult("PASS", "C08", "-", "all relative Markdown links resolve"))
    return results


def check_c09_todos(target_dir: Path, governed_files: list[str]) -> list[CheckResult]:
    canonical_count = 0
    non_canonical: list[tuple[str, str]] = []

    for rel in governed_files:
        path = target_dir / rel
        if not path.is_file():
            continue
        text = path.read_text("utf-8")
        for match in TODO_RE.finditer(text):
            todo_body = match.group(1).strip().rstrip(".,;)`")
            if todo_body in CANONICAL_TODOS:
                canonical_count += 1
            else:
                non_canonical.append((rel, todo_body))

    total = canonical_count + len(non_canonical)
    if total == 0:
        return [CheckResult("PASS", "C09", "-", "no remaining TODOs")]

    results = [
        CheckResult(
            "WARN",
            "C09",
            "-",
            f"{total} remaining TODO(s) ({canonical_count} canonical, {len(non_canonical)} non-canonical)",
        )
    ]
    for rel, todo_body in non_canonical:
        results.append(CheckResult("WARN", "C09", rel, f"non-canonical TODO: {todo_body}"))
    return results


def run_checks(target_dir: Path, cpp_mode: str) -> list[CheckResult]:
    governed_files = load_governed_files()
    ignore_patterns = load_ignore_patterns()
    expected_schema_version = load_expected_schema_version()

    if cpp_mode == "yes":
        is_cpp = True
    elif cpp_mode == "no":
        is_cpp = False
    else:
        is_cpp = detect_cpp_repo(target_dir)

    results: list[CheckResult] = []
    results.extend(check_c01_files_exist(target_dir, governed_files))
    c02_results, index_data = check_c02_repo_index(target_dir, expected_schema_version)
    results.extend(c02_results)
    results.extend(check_c03_placeholders(target_dir, governed_files))
    results.extend(check_c04_cpp_rules(target_dir, governed_files, is_cpp))
    results.extend(check_c05_clang_format(target_dir, governed_files, index_data))
    results.extend(check_c06_required_gates(target_dir))
    results.extend(check_c07_ignore_rules(target_dir, governed_files, ignore_patterns))
    results.extend(check_c08_relative_links(target_dir, governed_files, ignore_patterns))
    results.extend(check_c09_todos(target_dir, governed_files))
    return results


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify adapted governance files created by project-bootstrap-from-agents."
    )
    parser.add_argument("target_dir", help="Repository root to verify")
    parser.add_argument(
        "--cpp",
        choices=("auto", "yes", "no"),
        default="auto",
        help="Override C/C++ repository detection (default: auto)",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    target_dir = Path(args.target_dir)
    if not target_dir.is_dir():
        print(f"error: target directory does not exist: {target_dir}", file=sys.stderr)
        return 2

    results = run_checks(target_dir.resolve(), args.cpp)

    if args.format == "json":
        print(json.dumps([asdict(r) for r in results], indent=2))
    else:
        for item in results:
            print(f"{item.level} {item.check_id} {item.path} {item.message}")

    return 1 if any(r.level == "FAIL" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
