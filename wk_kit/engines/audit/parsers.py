"""Static analyzer output parsers, fingerprinting, deduplication, and high-signal summaries."""

from __future__ import annotations

from collections import Counter
import hashlib
from pathlib import Path
import re
from typing import Any, Optional
import xml.etree.ElementTree as ET

if __package__:
    from .git_scope import is_excluded_path, is_within
else:
    from git_scope import is_excluded_path, is_within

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


def resolve_diagnostic_path(raw_path: str, base_directory: Optional[str]) -> Path:
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate.resolve()
    if base_directory:
        return (Path(base_directory) / candidate).resolve()
    return candidate.resolve()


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
