#!/usr/bin/env python3
"""Run read-only cppcheck and clang-tidy scans over a filtered compile database."""

from __future__ import annotations

import argparse
from collections import Counter
import concurrent.futures
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any, Optional
import xml.etree.ElementTree as ET


PROFILES: dict[str, list[str]] = {
    "default": [
        "clang-analyzer-core.*",
        "clang-analyzer-cplusplus.*",
        "clang-analyzer-deadcode.*",
        "clang-analyzer-security.*",
        "clang-analyzer-unix.*",
        "clang-analyzer-optin.cplusplus.*",
        "bugprone-*",
        "performance-*",
        "portability-*",
        "readability-suspicious-call-argument",
        "readability-misleading-indentation",
        "readability-container-size-empty",
        "misc-redundant-expression",
    ],
    "exception": [
        "bugprone-exception-escape",
        "bugprone-unhandled-exception-at-new",
        "misc-throw-by-value-catch-by-reference",
        "performance-noexcept-move-constructor",
        "performance-noexcept-swap",
        "cert-err09-cpp",
        "cert-err58-cpp",
        "cert-err60-cpp",
        "hicpp-exception-baseclass",
    ],
    "concurrency": [
        "concurrency-*",
        "bugprone-spuriously-wake-up-functions",
        "cert-con*",
    ],
    "security": [
        "cert-*",
        "-cert-err09-cpp",
        "-cert-err58-cpp",
        "-cert-err60-cpp",
        "clang-analyzer-security.*",
    ],
    "performance": [
        "performance-*",
    ],
}

DEFAULT_CLANG_CHECKS = "-*," + ",".join(PROFILES["default"])

DEFAULT_GENERATED_REGEX = (
    r"(?:\.grpc\.pb\.(?:cc|cpp|cxx|h|hpp)$"
    r"|\.pb\.(?:cc|cpp|cxx|h|hpp)$"
    r"|/(?:moc|qrc|ui)_[^/]+\.(?:cc|cpp|cxx|h|hpp)$"
    r"|_generated\.(?:cc|cpp|cxx|h|hpp)$"
    r"|\.fb\.(?:cc|cpp|cxx|h|hpp)$"
    r"|\.capnp\.(?:c\+\+|cc|cpp|h|hpp)$"
    r"|\.(?:tab|yy)\.(?:c|cc|cpp|cxx|h|hpp)$)"
)

DIAGNOSTIC_RE = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<column>\d+): "
    r"(?P<severity>fatal error|error|warning|note): "
    r"(?P<message>.*?)(?: \[(?P<check>[^]]+)\])?$"
)

COMPAT_ERROR_RE = re.compile(
    r"(?:unknown argument|unsupported option|unknown warning option)"
    r":?\s*['\"]?(-[^'\"\s,\]]+)['\"]?",
    re.IGNORECASE,
)

MISSING_HEADER_RE = re.compile(r"['\"]([^'\"]+)['\"] file not found")

CPPCHECK_COVERAGE_GAP_IDS = frozenset(
    {
        "syntaxError",
        "preprocessorErrorDirective",
        "missingInclude",
        "unknownMacro",
        "internalAstError",
        "cppcheckError",
        "toomanyconfigs",
    }
)

HEADER_EXTENSIONS = frozenset({".h", ".hh", ".hpp", ".hxx", ".inl"})
BUILD_FILE_NAMES = frozenset({"CMakeLists.txt", "meson.build", "Makefile", "BUILD", "BUILD.bazel"})

HIGH_SIGNAL_FAMILIES: dict[str, tuple[str, ...]] = {
    "memory_lifetime": (
        "clang-analyzer-cplusplus.NewDelete",
        "clang-analyzer-unix.Malloc",
        "bugprone-use-after-move",
        "bugprone-dangling-handle",
        "memleak",
        "doubleFree",
        "deallocuse",
        "danglingLifetime",
        "useClosedFile",
        "resourceLeak",
    ),
    "null_and_bounds": (
        "clang-analyzer-core.NullDereference",
        "clang-analyzer-core.DivideZero",
        "clang-analyzer-core.UndefinedBinaryOperatorResult",
        "clang-analyzer-core.uninitialized",
        "clang-analyzer-security.ArrayBound",
        "nullPointer",
        "zerodiv",
        "arrayIndexOutOfBounds",
        "bufferAccessOutOfBounds",
        "uninitvar",
        "invalidIterator",
    ),
    "exception_safety": (
        "bugprone-exception-escape",
        "bugprone-unhandled-exception-at-new",
        "misc-throw-by-value-catch-by-reference",
        "performance-noexcept-",
        "cert-err",
        "hicpp-exception-baseclass",
        "exceptThrowInDestructor",
        "exceptRethrowCopy",
    ),
    "concurrency": (
        "concurrency-",
        "bugprone-spuriously-wake-up-functions",
        "cert-con",
        "clang-diagnostic-thread-safety",
    ),
}


def default_jobs() -> int:
    return max(1, (os.cpu_count() or 2) // 2)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Filter compile_commands.json and run cppcheck plus clang-tidy."
    )
    parser.add_argument("--root", required=True, help="Repository root")
    parser.add_argument(
        "--compile-db",
        required=True,
        help="compile_commands.json file or directory containing it",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Parent artifact output directory (a timestamped run subdir is created unless --output-exact)",
    )
    parser.add_argument(
        "--output-exact",
        action="store_true",
        help="Write directly into --output (must not exist or must be empty)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Repository-relative or absolute directory/file prefix to exclude; repeatable",
    )
    parser.add_argument(
        "--include-regex",
        help="Only include translation units whose repository-relative path matches",
    )
    parser.add_argument(
        "--changed-since",
        help="Only include translation units changed relative to this Git revision (plus dirty worktree)",
    )
    parser.add_argument(
        "--commit",
        help="Only include translation units changed in this single Git commit (excludes dirty worktree)",
    )
    parser.add_argument(
        "--generated-regex",
        default=DEFAULT_GENERATED_REGEX,
        help="Regex identifying generated translation units and diagnostics",
    )
    parser.add_argument("--jobs", type=int, default=default_jobs())
    parser.add_argument(
        "--cpp-standard",
        default="auto",
        help="Language standard for cppcheck ('auto' honors per-TU -std= in compile_commands.json)",
    )
    parser.add_argument(
        "--cppcheck-force",
        action="store_true",
        help="Pass --force to cppcheck instead of the default --max-configs=12",
    )
    parser.add_argument(
        "--cppcheck-build-dir",
        default=None,
        help="Optional directory for cppcheck --cppcheck-build-dir (disabled by default to avoid cppcheck 2.9 sidecar files inside the repo)",
    )
    parser.add_argument(
        "--cppcheck-timeout",
        type=int,
        default=600,
        help="Overall timeout in seconds for cppcheck",
    )
    parser.add_argument(
        "--profile",
        default="default",
        help="Comma-separated clang-tidy check profiles: default,exception,concurrency,security,performance",
    )
    parser.add_argument(
        "--clang-checks",
        default=None,
        help="Explicit clang-tidy --checks string (overrides --profile)",
    )
    parser.add_argument(
        "--tu-timeout",
        type=int,
        default=300,
        help="Per-translation-unit timeout in seconds for clang-tidy",
    )
    parser.add_argument(
        "--extra-arg",
        action="append",
        default=[],
        help="Additional argument appended via clang-tidy --extra-arg; repeatable",
    )
    parser.add_argument(
        "--extra-arg-before",
        action="append",
        default=[],
        help="Additional argument prepended via clang-tidy --extra-arg-before; repeatable",
    )
    parser.add_argument(
        "--no-default-extra-args",
        action="store_true",
        help="Disable default --extra-arg=-Wno-unknown-warning-option and profile extra args",
    )
    parser.add_argument(
        "--ignore-repo-clang-tidy",
        action="store_true",
        help="Pass --config={} to clang-tidy to ignore repository .clang-tidy files",
    )
    parser.add_argument("--skip-cppcheck", action="store_true")
    parser.add_argument("--skip-clang-tidy", action="store_true")
    parser.add_argument("--manifest-only", action="store_true")
    parser.add_argument(
        "--fail-on-tool-error",
        action="store_true",
        help="Exit nonzero when an analyzer reports failed TUs, parse error, or timeout",
    )
    return parser.parse_args(argv)


def resolve_compile_db(value: str) -> Path:
    path = Path(value).expanduser().resolve()
    return path / "compile_commands.json" if path.is_dir() else path


def validate_entry(entry: Any, index: int) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise ValueError(f"compile_commands.json entry #{index} must be a JSON object")
    for field in ("file", "directory"):
        value = entry.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"compile_commands.json entry #{index} missing non-empty string '{field}'"
            )
    has_cmd = isinstance(entry.get("command"), str) and bool(entry["command"].strip())
    has_args = isinstance(entry.get("arguments"), list) and len(entry["arguments"]) > 0
    if not has_cmd and not has_args:
        raise ValueError(
            f"compile_commands.json entry #{index} must contain 'command' or 'arguments'"
        )
    return entry


def entry_arguments(entry: dict[str, Any]) -> list[str]:
    args = entry.get("arguments")
    if isinstance(args, list) and args:
        return [str(token) for token in args]
    command = entry.get("command", "")
    if isinstance(command, str) and command.strip():
        try:
            return shlex.split(command)
        except ValueError:
            return command.split()
    return []


def normalized_entry_command(entry: dict[str, Any]) -> tuple[str, ...]:
    return tuple(entry_arguments(entry))


def resolve_source(entry: dict[str, Any]) -> Path:
    source = Path(entry["file"])
    if source.is_absolute():
        return source.resolve()
    return (Path(entry["directory"]) / source).resolve()


def resolve_diagnostic_path(raw_path: str, base_directory: Optional[str]) -> Path:
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate.resolve()
    if base_directory:
        return (Path(base_directory) / candidate).resolve()
    return candidate.resolve()


def is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def is_excluded_path(path: Path, exclusions: list[Path]) -> bool:
    return any(path == prefix or is_within(path, prefix) for prefix in exclusions)


def is_generated_relative(relative_posix: str, generated_re: re.Pattern[str]) -> bool:
    return bool(generated_re.search("/" + relative_posix.lstrip("/")))


def module_name_for(relative_posix: str) -> str:
    parts = Path(relative_posix).parts
    return parts[0] if len(parts) > 1 else "(root)"


def high_signal_family(check: str) -> Optional[str]:
    for family, prefixes in HIGH_SIGNAL_FAMILIES.items():
        if any(check.startswith(prefix) for prefix in prefixes):
            return family
    return None


def compute_fingerprint(
    root: Path,
    check: str,
    relative_file: str,
    line: int,
    message: str,
    _cache: Optional[dict[Path, list[str]]] = None,
) -> tuple[str, str]:
    file_path = root / relative_file
    if line > 0:
        lines: Optional[list[str]] = None
        if _cache is not None and file_path in _cache:
            lines = _cache[file_path]
        else:
            try:
                lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                lines = None
            if _cache is not None and lines is not None:
                _cache[file_path] = lines
        if lines is not None and 1 <= line <= len(lines):
            norm_line = re.sub(r"\s+", " ", lines[line - 1].strip())
            payload = f"{check}\0{relative_file}\0{norm_line}".encode("utf-8")
            return "sha1:" + hashlib.sha1(payload).hexdigest(), "source_line"

    norm_msg = re.sub(r"\s+", " ", message.strip())
    payload = f"{check}\0{relative_file}\0{norm_msg}".encode("utf-8")
    return "sha1:" + hashlib.sha1(payload).hexdigest(), "message_fallback"


def collect_git_info(root: Path) -> Optional[dict[str, Any]]:
    git_bin = shutil.which("git")
    if not git_bin:
        return None
    head_res = subprocess.run(
        [git_bin, "-C", str(root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if head_res.returncode != 0:
        return None
    status_res = subprocess.run(
        [git_bin, "-C", str(root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [line for line in status_res.stdout.splitlines() if line.strip()]
    untracked = sum(1 for line in lines if line.startswith("??"))
    return {
        "head": head_res.stdout.strip(),
        "dirty": bool(lines),
        "untracked_count": untracked,
    }


def collect_changed_files(root: Path, rev: str) -> tuple[set[Path], list[str]]:
    clean_rev = rev.strip()
    if not clean_rev or clean_rev.startswith("-"):
        raise ValueError(f"invalid --changed-since revision '{rev}': must be a non-empty Git revision not starting with '-'")
    git_bin = shutil.which("git")
    if not git_bin:
        raise ValueError("git is required for --changed-since")

    commands = [
        [git_bin, "-C", str(root), "diff", "--name-only", f"{clean_rev}...HEAD"],
        [git_bin, "-C", str(root), "diff", "--name-only"],
        [git_bin, "-C", str(root), "diff", "--cached", "--name-only"],
        [git_bin, "-C", str(root), "ls-files", "--others", "--exclude-standard"],
    ]
    changed_paths: set[Path] = set()
    changed_headers: set[str] = set()
    for idx, cmd in enumerate(commands):
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if idx == 0 and res.returncode != 0:
            raise ValueError(f"invalid --changed-since revision '{rev}': {res.stderr.strip()}")
        for rel in res.stdout.splitlines():
            rel = rel.strip()
            if not rel:
                continue
            full = (root / rel).resolve()
            changed_paths.add(full)
            if Path(rel).suffix.lower() in HEADER_EXTENSIONS:
                changed_headers.add(rel)
    return changed_paths, sorted(changed_headers)


def collect_commit_files(root: Path, rev: str) -> tuple[set[Path], list[str]]:
    """Return non-deleted file paths and header paths touched by a single Git commit.

    Resolves ``rev`` to a canonical commit SHA, uses first-parent diff for merge
    commits, includes root commits, and excludes dirty worktree entries.
    Raises ``ValueError`` if git is unavailable or ``rev`` is empty, option-like,
    or cannot be resolved to a commit.
    """
    clean_rev = rev.strip()
    if not clean_rev or clean_rev.startswith("-"):
        raise ValueError(f"invalid --commit revision '{rev}': must be a non-empty Git commit revision not starting with '-'")
    git_bin = shutil.which("git")
    if not git_bin:
        raise ValueError("git is required for --commit")

    verify_res = subprocess.run(
        [git_bin, "-C", str(root), "rev-parse", "--verify", "--quiet", f"{clean_rev}^{{commit}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    commit_sha = verify_res.stdout.strip()
    if verify_res.returncode != 0 or not commit_sha:
        raise ValueError(f"invalid --commit revision '{rev}': {verify_res.stderr.strip() or 'commit not found'}")

    diff_res = subprocess.run(
        [
            git_bin,
            "-c",
            "core.quotepath=false",
            "-C",
            str(root),
            "show",
            "--format=",
            "--name-only",
            "-m",
            "--first-parent",
            "--diff-filter=d",
            "-z",
            commit_sha,
            "--",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if diff_res.returncode != 0:
        raise ValueError(f"failed to inspect --commit '{rev}': {diff_res.stderr.strip()}")

    changed_paths: set[Path] = set()
    changed_headers: set[str] = set()
    for rel in diff_res.stdout.split("\0"):
        if not rel:
            continue
        full = (root / rel).resolve()
        changed_paths.add(full)
        if Path(rel).suffix.lower() in HEADER_EXTENSIONS:
            changed_headers.add(rel)
    return changed_paths, sorted(changed_headers)


def find_stale_build_inputs(
    root: Path, compile_db: Path, exclusions: list[Path]
) -> tuple[str, list[str]]:
    db_mtime = compile_db.stat().st_mtime
    db_iso = datetime.fromtimestamp(db_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stale: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath).resolve()
        dirnames[:] = [
            name
            for name in dirnames
            if name != ".git" and not is_excluded_path((current / name).resolve(), exclusions)
        ]
        for filename in filenames:
            if filename not in BUILD_FILE_NAMES and not filename.endswith(".cmake"):
                continue
            candidate = (current / filename).resolve()
            if is_excluded_path(candidate, exclusions):
                continue
            try:
                if candidate.stat().st_mtime > db_mtime:
                    stale.append(candidate.relative_to(root).as_posix())
            except OSError:
                continue
    return db_iso, sorted(stale)


def prepare_run_directory(
    output_arg: Path, exact: bool, git_info: Optional[dict[str, Any]]
) -> Path:
    if exact:
        if output_arg.exists():
            if not output_arg.is_dir():
                raise ValueError(f"--output exists and is not a directory: {output_arg}")
            if any(output_arg.iterdir()):
                raise ValueError(f"--output-exact directory is not empty: {output_arg}")
        output_arg.mkdir(parents=True, exist_ok=True)
        return output_arg

    output_arg.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    rev_tag = git_info["head"][:7] if git_info and git_info.get("head") else "nogit"
    base_name = f"{stamp}-{rev_tag}"
    candidate = output_arg / base_name
    suffix = 2
    while candidate.exists():
        candidate = output_arg / f"{base_name}-{suffix}"
        suffix += 1
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate


def resolve_profiles(profile_arg: str, clang_checks_override: Optional[str]) -> tuple[list[str], str, list[str]]:
    if clang_checks_override is not None:
        return [], clang_checks_override, []
    names = [part.strip() for part in profile_arg.split(",") if part.strip()]
    if not names:
        raise ValueError("--profile must specify at least one profile name")
    unknown = [name for name in names if name not in PROFILES]
    if unknown:
        valid = ",".join(sorted(PROFILES.keys()))
        raise ValueError(f"unknown --profile value(s): {', '.join(unknown)} (valid: {valid})")
    has_exception = "exception" in names
    checks: list[str] = ["-*"]
    seen: set[str] = set()
    profile_extra_args: list[str] = []
    for name in names:
        for check in PROFILES[name]:
            if (
                name == "security"
                and has_exception
                and check in ("-cert-err09-cpp", "-cert-err58-cpp", "-cert-err60-cpp")
            ):
                continue
            if check not in seen:
                checks.append(check)
                seen.add(check)
        if name == "concurrency":
            profile_extra_args.append("-Wthread-safety")
    return names, ",".join(checks), profile_extra_args


def detect_unavailable_checks(clang_tidy: str, checks_expr: str) -> list[str]:
    explicit_positive = [
        token.strip()
        for token in checks_expr.split(",")
        if token.strip() and not token.strip().startswith("-") and "*" not in token
    ]
    if not explicit_positive:
        return []
    res = subprocess.run(
        [clang_tidy, "--list-checks", f"--checks={checks_expr}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return []
    listed = {
        line.strip()
        for line in res.stdout.splitlines()
        if line.strip() and not line.strip().startswith("Enabled checks:")
    }
    if not listed:
        return []
    return sorted(check for check in explicit_positive if check not in listed)


def tool_version(binary: str) -> str:
    result = subprocess.run(
        [binary, "--version"], capture_output=True, text=True, check=False
    )
    text = (result.stdout or result.stderr).strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines:
        if re.search(r"\bversion\b", line, re.IGNORECASE):
            return line
    return lines[0] if lines else "unknown"


def parse_clang_major_version(version_text: str) -> Optional[int]:
    match = re.search(r"\bversion\s+(\d+)(?:\.\d+)*", version_text, re.IGNORECASE)
    if not match:
        match = re.search(r"\b(\d+)\.\d+(?:\.\d+)?", version_text)
    return int(match.group(1)) if match else None


def detect_observed_standards(entries: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for entry in entries:
        tokens = entry_arguments(entry)
        std_val: Optional[str] = None
        for idx, token in enumerate(tokens):
            if token.startswith("-std="):
                std_val = token[len("-std=") :]
            elif token.startswith("--std="):
                std_val = token[len("--std=") :]
            elif token in ("-std", "--std") and idx + 1 < len(tokens):
                std_val = tokens[idx + 1]
        if std_val:
            counts[std_val] += 1
    return dict(sorted(counts.items()))


def run_command(command: list[str], timeout: Optional[int] = None) -> dict[str, Any]:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        return {
            "command": shlex.join(command),
            "return_code": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout.decode("utf-8", "replace") if exc.stdout else "")
        stderr = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr.decode("utf-8", "replace") if exc.stderr else "")
        return {
            "command": shlex.join(command),
            "return_code": -1,
            "stdout": stdout,
            "stderr": stderr,
            "timed_out": True,
        }


def filter_database(
    entries: list[dict[str, Any]],
    root: Path,
    exclusions: list[Path],
    include_re: Optional[re.Pattern[str]],
    generated_re: re.Pattern[str],
    changed_paths: Optional[set[Path]] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], int]:
    included: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    seen_commands: dict[Path, tuple[str, ...]] = {}
    duplicate_with_different_flags = 0

    for idx, raw_entry in enumerate(entries):
        entry = validate_entry(raw_entry, idx)
        source = resolve_source(entry)
        cmd_sig = normalized_entry_command(entry)
        reason = ""
        if source in seen_commands:
            if seen_commands[source] != cmd_sig:
                reason = "duplicate translation unit (different compile flags)"
                duplicate_with_different_flags += 1
            else:
                reason = "duplicate translation unit"
        elif not is_within(source, root):
            reason = "outside repository root"
        elif is_excluded_path(source, exclusions):
            reason = "excluded path"
        else:
            relative = source.relative_to(root).as_posix()
            if is_generated_relative(relative, generated_re):
                reason = "generated source"
            elif include_re and not include_re.search(relative):
                reason = "outside include regex"
            elif changed_paths is not None and source not in changed_paths:
                reason = "unchanged"

        if reason:
            excluded.append({"file": str(source), "reason": reason})
            continue

        normalized = dict(entry)
        normalized["file"] = str(source)
        included.append(normalized)
        seen_commands[source] = cmd_sig

    included.sort(key=lambda item: item["file"])
    excluded.sort(key=lambda item: (item["reason"], item["file"]))
    return included, excluded, duplicate_with_different_flags


def parse_cppcheck_xml(
    xml_text: str,
    root: Path,
    exclusions: list[Path],
    generated_re: re.Pattern[str],
) -> dict[str, Any]:
    tree_root = ET.fromstring(xml_text)
    errors_node = tree_root.find("errors")
    if errors_node is None:
        return {
            "raw_errors": 0,
            "project_errors": 0,
            "inconclusive_errors": 0,
            "findings": [],
            "by_id": {},
            "by_module": {},
            "coverage_gaps": {"count": 0, "by_id": {}, "files": []},
        }

    raw_errors = 0
    inconclusive_errors = 0
    findings: list[dict[str, Any]] = []
    by_id: Counter[str] = Counter()
    by_module: Counter[str] = Counter()
    gap_by_id: Counter[str] = Counter()
    gap_files: set[str] = set()
    line_cache: dict[Path, list[str]] = {}

    for err in errors_node.findall("error"):
        raw_errors += 1
        err_id = err.attrib.get("id", "unknown")
        severity = err.attrib.get("severity", "warning")
        msg = err.attrib.get("msg", "")
        verbose = err.attrib.get("verbose", msg)
        inconclusive = err.attrib.get("inconclusive", "").lower() == "true"
        cwe_raw = err.attrib.get("cwe")
        cwe = int(cwe_raw) if cwe_raw and cwe_raw.isdigit() else None
        file0 = err.attrib.get("file0")

        locations = err.findall("location")
        if locations:
            primary = locations[0]
            raw_file = primary.attrib.get("file") or file0 or ""
            line = int(primary.attrib.get("line", "0") or 0)
            column = int(primary.attrib.get("column", "0") or 0)
            notes = []
            for extra_loc in locations[1:]:
                extra_file = extra_loc.attrib.get("file", "")
                extra_rel = extra_file
                if extra_file:
                    resolved_extra = resolve_diagnostic_path(extra_file, None)
                    if is_within(resolved_extra, root):
                        extra_rel = resolved_extra.relative_to(root).as_posix()
                notes.append(
                    {
                        "file": extra_rel,
                        "line": int(extra_loc.attrib.get("line", "0") or 0),
                        "column": int(extra_loc.attrib.get("column", "0") or 0),
                        "message": extra_loc.attrib.get("info", ""),
                    }
                )
        else:
            raw_file = file0 or ""
            line = 0
            column = 0
            notes = []

        if err_id in CPPCHECK_COVERAGE_GAP_IDS:
            gap_rel = raw_file
            if raw_file:
                resolved_gap = resolve_diagnostic_path(raw_file, None)
                if is_within(resolved_gap, root):
                    if is_excluded_path(resolved_gap, exclusions):
                        continue
                    gap_rel = resolved_gap.relative_to(root).as_posix()
            gap_by_id[err_id] += 1
            if gap_rel:
                gap_files.add(gap_rel)
            continue

        if not raw_file:
            continue
        resolved = resolve_diagnostic_path(raw_file, None)
        if not is_within(resolved, root):
            continue
        if is_excluded_path(resolved, exclusions):
            continue
        relative = resolved.relative_to(root).as_posix()
        if is_generated_relative(relative, generated_re):
            continue

        tu_rel = relative
        if file0:
            resolved_tu = resolve_diagnostic_path(file0, None)
            if is_within(resolved_tu, root):
                tu_rel = resolved_tu.relative_to(root).as_posix()

        fp, fp_mode = compute_fingerprint(root, err_id, relative, line, msg, line_cache)
        by_id[err_id] += 1
        by_module[module_name_for(relative)] += 1
        if inconclusive:
            inconclusive_errors += 1
        findings.append(
            {
                "tool": "cppcheck",
                "check": err_id,
                "severity": severity,
                "inconclusive": inconclusive,
                "cwe": cwe,
                "file": relative,
                "line": line,
                "column": column,
                "message": msg,
                "verbose": verbose,
                "notes": notes,
                "translation_units": [tu_rel],
                "fingerprint": fp,
                "fingerprint_mode": fp_mode,
            }
        )

    return {
        "raw_errors": raw_errors,
        "project_errors": len(findings),
        "inconclusive_errors": inconclusive_errors,
        "findings": findings,
        "by_id": dict(sorted(by_id.items())),
        "by_module": dict(sorted(by_module.items())),
        "coverage_gaps": {
            "count": sum(gap_by_id.values()),
            "by_id": dict(sorted(gap_by_id.items())),
            "files": sorted(gap_files),
        },
    }


def parse_clang_tidy_output(
    combined_output: str,
    base_directory: Optional[str],
    root: Path,
    exclusions: list[Path],
    generated_re: re.Pattern[str],
    tu_relative: Optional[str] = None,
    _line_cache: Optional[dict[Path, list[str]]] = None,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    project_lines: list[str] = []
    compat_options: list[str] = []
    missing_generated_headers: set[str] = set()
    has_compile_error = False
    current_finding: Optional[dict[str, Any]] = None

    for line in combined_output.splitlines():
        compat_match = COMPAT_ERROR_RE.search(line)
        if compat_match:
            compat_options.append(compat_match.group(1))
            current_finding = None
            continue

        missing_match = MISSING_HEADER_RE.search(line)
        if missing_match:
            header_name = missing_match.group(1)
            if is_generated_relative(header_name, generated_re):
                missing_generated_headers.add(header_name)

        match = DIAGNOSTIC_RE.match(line)
        if not match:
            continue

        severity = match.group("severity")
        raw_file = match.group("file")
        line_no = int(match.group("line"))
        col_no = int(match.group("column"))
        msg = match.group("message")
        check = match.group("check") or "clang-diagnostic"

        if severity == "note":
            if current_finding is not None:
                note_path = resolve_diagnostic_path(raw_file, base_directory)
                note_file = (
                    note_path.relative_to(root).as_posix()
                    if is_within(note_path, root)
                    else raw_file
                )
                current_finding["notes"].append(
                    {
                        "file": note_file,
                        "line": line_no,
                        "column": col_no,
                        "message": msg,
                    }
                )
            continue

        if severity in ("error", "fatal error") or "clang-diagnostic-error" in check:
            has_compile_error = True

        diagnostic_path = resolve_diagnostic_path(raw_file, base_directory)
        if (
            not is_within(diagnostic_path, root)
            or is_excluded_path(diagnostic_path, exclusions)
        ):
            current_finding = None
            continue

        relative = diagnostic_path.relative_to(root).as_posix()
        if is_generated_relative(relative, generated_re):
            current_finding = None
            continue

        normalized_line = f"{relative}:{line_no}:{col_no}: {severity}: {msg}"
        if match.group("check"):
            normalized_line += f" [{match.group('check')}]"
        project_lines.append(normalized_line)

        fp, fp_mode = compute_fingerprint(root, check, relative, line_no, msg, _line_cache)
        entry_finding: dict[str, Any] = {
            "tool": "clang-tidy",
            "check": check,
            "severity": severity,
            "inconclusive": False,
            "cwe": None,
            "file": relative,
            "line": line_no,
            "column": col_no,
            "message": msg,
            "notes": [],
            "translation_units": [tu_relative or relative],
            "fingerprint": fp,
            "fingerprint_mode": fp_mode,
        }
        findings.append(entry_finding)
        current_finding = entry_finding

    return {
        "findings": findings,
        "project_lines": project_lines,
        "compat_options": compat_options,
        "missing_generated_headers": sorted(missing_generated_headers),
        "has_compile_error": has_compile_error,
    }


def classify_tu_outcome(
    return_code: int,
    timed_out: bool,
    combined_output: str,
    parsed_tu: dict[str, Any],
) -> str:
    if timed_out:
        return "timeout"
    if (
        return_code < 0
        or "Stack dump:" in combined_output
        or "PLEASE submit a bug report" in combined_output
    ):
        return "crash"
    if parsed_tu["compat_options"]:
        return "compat_error"
    if return_code != 0 or parsed_tu["has_compile_error"]:
        return "compile_error"
    if parsed_tu["findings"]:
        return "diagnostics"
    return "clean"


def deduplicate_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in findings:
        key = (
            item["tool"],
            item["check"],
            item["file"],
            item["line"],
            item["column"],
            item["message"],
        )
        if key not in merged:
            copy_item = dict(item)
            copy_item["translation_units"] = sorted(set(item["translation_units"]))
            copy_item["notes"] = list(item["notes"])
            merged[key] = copy_item
        else:
            existing = merged[key]
            existing["translation_units"] = sorted(
                set(existing["translation_units"]) | set(item["translation_units"])
            )
            if len(item["notes"]) > len(existing["notes"]):
                existing["notes"] = list(item["notes"])
    return sorted(
        merged.values(),
        key=lambda f: (f["file"], f["line"], f["column"], f["tool"], f["check"]),
    )


def summarize_high_signal(findings: list[dict[str, Any]]) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    for item in findings:
        family = high_signal_family(item["check"])
        if family:
            counts[family] += 1
    return {
        "total": sum(counts.values()),
        "by_family": dict(sorted(counts.items())),
    }


def build_clang_tidy_command(
    clang_tidy: str,
    output: Path,
    source: str,
    checks: str,
    header_filter: str,
    exclude_header_filter: Optional[str],
    extra_args: list[str],
    extra_args_before: list[str],
    ignore_repo_config: bool,
) -> list[str]:
    command = [
        clang_tidy,
        "--quiet",
        "-p",
        str(output),
        f"--checks={checks}",
        "--warnings-as-errors=-*",
        f"--header-filter={header_filter}",
    ]
    if ignore_repo_config:
        command.append("--config={}")
    if exclude_header_filter is not None:
        command.append(f"--exclude-header-filter={exclude_header_filter}")
    for arg in extra_args_before:
        command.append(f"--extra-arg-before={arg}")
    for arg in extra_args:
        command.append(f"--extra-arg={arg}")
    command.append(source)
    return command


def clang_job(
    clang_tidy: str,
    output: Path,
    entry: dict[str, Any],
    checks: str,
    header_filter: str,
    exclude_header_filter: Optional[str],
    extra_args: list[str],
    extra_args_before: list[str],
    ignore_repo_config: bool,
    timeout: int,
) -> dict[str, Any]:
    source = entry["file"]
    command = build_clang_tidy_command(
        clang_tidy=clang_tidy,
        output=output,
        source=source,
        checks=checks,
        header_filter=header_filter,
        exclude_header_filter=exclude_header_filter,
        extra_args=extra_args,
        extra_args_before=extra_args_before,
        ignore_repo_config=ignore_repo_config,
    )
    result = run_command(command, timeout=timeout)
    result["file"] = source
    result["directory"] = entry["directory"]
    return result


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    root = Path(args.root).expanduser().resolve()
    compile_db = resolve_compile_db(args.compile_db)
    output_base = Path(args.output).expanduser().resolve()

    if not root.is_dir():
        print(f"repository root does not exist: {root}", file=sys.stderr)
        return 2
    if not compile_db.is_file():
        print(f"compilation database does not exist: {compile_db}", file=sys.stderr)
        return 2
    if args.jobs < 1:
        print("--jobs must be greater than zero", file=sys.stderr)
        return 2
    if args.tu_timeout < 1 or args.cppcheck_timeout < 1:
        print("timeout values must be greater than zero", file=sys.stderr)
        return 2

    try:
        profile_names, effective_checks, profile_extra_args = resolve_profiles(
            args.profile, args.clang_checks
        )
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    try:
        raw_entries = json.loads(compile_db.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"cannot read compilation database: {error}", file=sys.stderr)
        return 2
    if not isinstance(raw_entries, list):
        print("compilation database root must be a JSON array", file=sys.stderr)
        return 2

    exclusions = []
    for value in args.exclude:
        path = Path(value).expanduser()
        exclusions.append(
            (root / path).resolve() if not path.is_absolute() else path.resolve()
        )

    try:
        include_re = re.compile(args.include_regex) if args.include_regex else None
        generated_re = re.compile(args.generated_regex)
    except re.error as error:
        print(f"invalid regular expression: {error}", file=sys.stderr)
        return 2

    changed_paths: Optional[set[Path]] = None
    changed_headers: list[str] = []
    if args.changed_since is not None and args.commit is not None:
        print("Error: --changed-since and --commit are mutually exclusive", file=sys.stderr)
        return 2
    if args.changed_since is not None:
        try:
            changed_paths, changed_headers = collect_changed_files(root, args.changed_since)
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 2
    elif args.commit is not None:
        try:
            changed_paths, changed_headers = collect_commit_files(root, args.commit)
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 2

    try:
        included, excluded, duplicate_diff = filter_database(
            raw_entries, root, exclusions, include_re, generated_re, changed_paths
        )
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    git_info = collect_git_info(root)
    compile_db_mtime, stale_inputs = find_stale_build_inputs(root, compile_db, exclusions)
    has_git_filter = args.changed_since is not None or args.commit is not None
    header_only_warning = bool(changed_headers) and (
        len(included) == 0 or has_git_filter
    )

    if not included and not (has_git_filter and changed_headers):
        print("no translation units remain after filtering", file=sys.stderr)
        return 2

    try:
        run_dir = prepare_run_directory(output_base, args.output_exact, git_info)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    filtered_db = run_dir / "compile_commands.json"
    filtered_db.write_text(json.dumps(included, indent=2) + "\n", encoding="utf-8")

    manifest = {
        "root": str(root),
        "input_compile_database": str(compile_db),
        "git": git_info,
        "compile_db_mtime": compile_db_mtime,
        "stale_build_inputs": stale_inputs,
        "command_line": shlex.join(sys.argv if argv is None else ["run_static_analysis.py", *argv]),
        "python_version": sys.version.split()[0],
        "focused_scan": bool(args.include_regex or has_git_filter),
        "include_regex": args.include_regex,
        "changed_since": args.changed_since,
        "commit": args.commit,
        "changed_headers": changed_headers,
        "header_only_changes_warning": header_only_warning,
        "generated_regex": args.generated_regex,
        "excluded_prefixes": [str(path) for path in exclusions],
        "original_translation_units": len(raw_entries),
        "included_translation_units": len(included),
        "excluded_translation_units": len(excluded),
        "duplicate_with_different_flags": duplicate_diff,
        "included": [entry["file"] for entry in included],
        "excluded": excluded,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    manifest_summary = {
        "path": str(manifest_path),
        "root": manifest["root"],
        "input_compile_database": manifest["input_compile_database"],
        "git": manifest["git"],
        "compile_db_mtime": manifest["compile_db_mtime"],
        "stale_build_inputs": manifest["stale_build_inputs"],
        "focused_scan": manifest["focused_scan"],
        "include_regex": manifest["include_regex"],
        "changed_since": manifest["changed_since"],
        "commit": manifest["commit"],
        "header_only_changes_warning": manifest["header_only_changes_warning"],
        "excluded_prefixes": manifest["excluded_prefixes"],
        "original_translation_units": manifest["original_translation_units"],
        "included_translation_units": manifest["included_translation_units"],
        "excluded_translation_units": manifest["excluded_translation_units"],
        "duplicate_with_different_flags": manifest["duplicate_with_different_flags"],
    }

    summary: dict[str, Any] = {
        "schema_version": 2,
        "run_dir": str(run_dir),
        "manifest": manifest_summary,
        "cppcheck": {"status": "skipped"},
        "clang_tidy": {"status": "skipped"},
        "high_signal_summary": {"total": 0, "by_family": {}},
        "artifacts": {
            "compile_database": str(filtered_db),
            "manifest": str(manifest_path),
        },
    }

    if args.manifest_only or not included:
        merged_path = run_dir / "analyzer-findings.json"
        merged_path.write_text(
            json.dumps({"schema_version": 1, "findings": []}, indent=2) + "\n",
            encoding="utf-8",
        )
        summary["artifacts"]["analyzer_findings"] = str(merged_path)
        (run_dir / "summary.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(summary, indent=2))
        return 0

    tool_error = False
    tool_unavailable = False
    all_findings: list[dict[str, Any]] = []

    if not args.skip_cppcheck:
        cppcheck = shutil.which("cppcheck")
        if not cppcheck:
            summary["cppcheck"] = {
                "status": "unavailable",
                "reason": "cppcheck is not installed or not on PATH",
            }
            tool_unavailable = True
        else:
            observed_standards = detect_observed_standards(included)
            cppcheck_cmd = [
                cppcheck,
                f"--project={filtered_db}",
                "--enable=warning,performance,portability",
                "--inconclusive",
                "-j",
                str(args.jobs),
                "--suppress=missingIncludeSystem",
                "--xml",
                "--xml-version=2",
            ]
            if args.cppcheck_build_dir:
                cppcheck_build_dir = Path(args.cppcheck_build_dir).expanduser().resolve()
                cppcheck_build_dir.mkdir(parents=True, exist_ok=True)
                cppcheck_cmd.append(f"--cppcheck-build-dir={cppcheck_build_dir}")
            if args.cppcheck_force:
                cppcheck_cmd.append("--force")
            else:
                cppcheck_cmd.append("--max-configs=12")

            if args.cpp_standard != "auto":
                cppcheck_cmd.append(f"--std={args.cpp_standard}")
                std_mode = f"explicit:{args.cpp_standard}"
            elif observed_standards:
                std_mode = "auto-from-compile-db"
            else:
                std_mode = "auto-default"

            for prefix in exclusions:
                cppcheck_cmd.append(f"--suppress=*:{prefix}/*")

            cpp_result = run_command(cppcheck_cmd, timeout=args.cppcheck_timeout)
            stdout_text = cpp_result.pop("stdout")
            stderr_text = cpp_result.pop("stderr")
            timed_out = cpp_result.pop("timed_out")
            (run_dir / "cppcheck.stdout.log").write_text(stdout_text, encoding="utf-8")
            (run_dir / "cppcheck.xml").write_text(stderr_text, encoding="utf-8")

            if timed_out:
                cpp_status = "timeout"
            elif cpp_result["return_code"] != 0:
                cpp_status = "failed"
            else:
                cpp_status = "completed"

            parsed_cpp: dict[str, Any] = {
                "raw_errors": 0,
                "project_errors": 0,
                "inconclusive_errors": 0,
                "findings": [],
                "by_id": {},
                "by_module": {},
                "coverage_gaps": {"count": 0, "by_id": {}, "files": []},
            }
            parse_error: Optional[str] = None
            if not timed_out:
                try:
                    parsed_cpp = parse_cppcheck_xml(
                        stderr_text, root, exclusions, generated_re
                    )
                except ET.ParseError as error:
                    cpp_status = "failed"
                    parse_error = str(error)

            cpp_findings = deduplicate_findings(parsed_cpp["findings"])
            all_findings.extend(cpp_findings)
            cppcheck_findings_path = run_dir / "cppcheck.findings.json"
            cppcheck_findings_path.write_text(
                json.dumps({"schema_version": 1, "findings": cpp_findings}, indent=2) + "\n",
                encoding="utf-8",
            )

            cpp_summary: dict[str, Any] = {
                "status": cpp_status,
                "version": tool_version(cppcheck),
                "command": cpp_result["command"],
                "return_code": cpp_result["return_code"],
                "std_mode": std_mode,
                "observed_standards": observed_standards,
                "raw_errors": parsed_cpp["raw_errors"],
                "project_errors": len(cpp_findings),
                "inconclusive_errors": sum(1 for item in cpp_findings if item["inconclusive"]),
                "coverage_gaps": parsed_cpp["coverage_gaps"],
                "by_id": dict(sorted(Counter(item["check"] for item in cpp_findings).items())),
                "by_module": dict(
                    sorted(Counter(module_name_for(item["file"]) for item in cpp_findings).items())
                ),
            }
            if parse_error:
                cpp_summary["xml_parse_error"] = parse_error
            summary["cppcheck"] = cpp_summary
            summary["artifacts"]["cppcheck_xml"] = str(run_dir / "cppcheck.xml")
            summary["artifacts"]["cppcheck_findings"] = str(cppcheck_findings_path)
            tool_error = tool_error or (cpp_status != "completed")

    if not args.skip_clang_tidy:
        clang_tidy = shutil.which("clang-tidy")
        if not clang_tidy:
            summary["clang_tidy"] = {
                "status": "unavailable",
                "reason": "clang-tidy is not installed or not on PATH",
            }
            tool_unavailable = True
        else:
            clang_ver = tool_version(clang_tidy)
            major_version = parse_clang_major_version(clang_ver)
            exclude_header_supported = major_version is not None and major_version >= 19
            unavailable_checks = detect_unavailable_checks(clang_tidy, effective_checks)

            header_filter = "^" + re.escape(str(root)) + "/"
            exclude_header_filter: Optional[str] = None
            if exclude_header_supported:
                if exclusions:
                    exclude_header_filter = (
                        "^(?:"
                        + "|".join(re.escape(str(path)) for path in exclusions)
                        + ")(?:/|$)"
                    )
                else:
                    exclude_header_filter = r"a^"

            effective_extra_args: list[str] = []
            if not args.no_default_extra_args:
                effective_extra_args.append("-Wno-unknown-warning-option")
                effective_extra_args.extend(profile_extra_args)
            effective_extra_args.extend(args.extra_arg)

            results: list[dict[str, Any]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
                futures = [
                    executor.submit(
                        clang_job,
                        clang_tidy,
                        run_dir,
                        entry,
                        effective_checks,
                        header_filter,
                        exclude_header_filter,
                        effective_extra_args,
                        args.extra_arg_before,
                        args.ignore_repo_clang_tidy,
                        args.tu_timeout,
                    )
                    for entry in included
                ]
                for future in concurrent.futures.as_completed(futures):
                    results.append(future.result())
            results.sort(key=lambda item: item["file"])

            raw_chunks: list[str] = []
            primary_diagnostics: set[str] = set()
            raw_clang_findings: list[dict[str, Any]] = []
            compat_counter: Counter[str] = Counter()
            missing_gen_headers: set[str] = set()
            outcomes: dict[str, int] = {
                "clean": 0,
                "diagnostics": 0,
                "compile_error": 0,
                "compat_error": 0,
                "crash": 0,
                "timeout": 0,
            }
            failed_files: dict[str, list[str]] = {
                "compile_error": [],
                "compat_error": [],
                "crash": [],
                "timeout": [],
            }
            line_cache: dict[Path, list[str]] = {}

            for result in results:
                combined = result.pop("stdout") + result.pop("stderr")
                timed_out = result.pop("timed_out")
                raw_chunks.append(f"===== {result['file']} =====\n{combined}")
                tu_rel = Path(result["file"]).relative_to(root).as_posix()
                parsed_tu = parse_clang_tidy_output(
                    combined_output=combined,
                    base_directory=result.get("directory"),
                    root=root,
                    exclusions=exclusions,
                    generated_re=generated_re,
                    tu_relative=tu_rel,
                    _line_cache=line_cache,
                )
                outcome = classify_tu_outcome(
                    return_code=result["return_code"],
                    timed_out=timed_out,
                    combined_output=combined,
                    parsed_tu=parsed_tu,
                )
                outcomes[outcome] += 1
                if outcome in failed_files:
                    failed_files[outcome].append(tu_rel)

                primary_diagnostics.update(parsed_tu["project_lines"])
                raw_clang_findings.extend(parsed_tu["findings"])
                compat_counter.update(parsed_tu["compat_options"])
                missing_gen_headers.update(parsed_tu["missing_generated_headers"])

            clang_findings = deduplicate_findings(raw_clang_findings)
            all_findings.extend(clang_findings)

            raw_log_path = run_dir / "clang-tidy.raw.log"
            raw_log_path.write_text("\n".join(raw_chunks), encoding="utf-8")
            diag_log_path = run_dir / "clang-tidy.diagnostics.log"
            diag_log_path.write_text(
                "\n".join(sorted(primary_diagnostics))
                + ("\n" if primary_diagnostics else ""),
                encoding="utf-8",
            )
            clang_findings_path = run_dir / "clang-tidy.findings.json"
            clang_findings_path.write_text(
                json.dumps({"schema_version": 1, "findings": clang_findings}, indent=2) + "\n",
                encoding="utf-8",
            )

            failed_count = sum(len(items) for items in failed_files.values())
            succeeded_count = outcomes["clean"] + outcomes["diagnostics"]
            if failed_count == 0:
                clang_status = "completed"
            elif succeeded_count > 0:
                clang_status = "partial"
            else:
                clang_status = "failed"

            summary["clang_tidy"] = {
                "status": clang_status,
                "version": clang_ver,
                "major_version": major_version,
                "exclude_header_filter_supported": exclude_header_supported,
                "profiles": profile_names,
                "checks": effective_checks,
                "unavailable_checks": unavailable_checks,
                "translation_units": len(results),
                "completed_translation_units": succeeded_count,
                "failed_translation_units": failed_count,
                "tu_outcomes": outcomes,
                "failed_files": failed_files,
                "compat_errors": {
                    "count": sum(compat_counter.values()),
                    "top_unknown_options": [opt for opt, _ in compat_counter.most_common(10)],
                },
                "missing_generated_headers": sorted(missing_gen_headers),
                "unique_project_diagnostics": len(clang_findings),
                "by_check": dict(
                    sorted(Counter(item["check"] for item in clang_findings).items())
                ),
                "by_module": dict(
                    sorted(
                        Counter(module_name_for(item["file"]) for item in clang_findings).items()
                    )
                ),
            }
            summary["artifacts"]["clang_tidy_diagnostics"] = str(diag_log_path)
            summary["artifacts"]["clang_tidy_raw_log"] = str(raw_log_path)
            summary["artifacts"]["clang_tidy_findings"] = str(clang_findings_path)
            tool_error = tool_error or (failed_count > 0)

    merged_findings = deduplicate_findings(all_findings)
    merged_path = run_dir / "analyzer-findings.json"
    merged_path.write_text(
        json.dumps({"schema_version": 1, "findings": merged_findings}, indent=2) + "\n",
        encoding="utf-8",
    )
    summary["high_signal_summary"] = summarize_high_signal(merged_findings)
    summary["artifacts"]["analyzer_findings"] = str(merged_path)

    (run_dir / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    if tool_unavailable:
        return 2
    return 1 if args.fail_on_tool_error and tool_error else 0


if __name__ == "__main__":
    sys.exit(main())
