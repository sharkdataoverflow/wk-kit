"""System tool preflight checks for `wk init`."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Callable

VERSION_RE = re.compile(r"\b(\d+)\.(\d+)(?:\.(\d+))?")


@dataclass(frozen=True)
class ToolRequirement:
    name: str
    level: str  # "required" | "recommended"
    min_version: tuple[int, ...] | None
    purpose: str


def parse_version(text: str) -> tuple[int, ...] | None:
    """Extract a numeric version tuple from `--version` output."""
    lines = [line.strip() for line in text.splitlines() if line.strip()][:5]
    # Prefer lines explicitly mentioning 'version' (e.g. clang-tidy outputs LLVM header on line 1)
    ordered = sorted(lines, key=lambda ln: 0 if "version" in ln.lower() else 1)
    for line in ordered:
        match = VERSION_RE.search(line)
        if match:
            parts = [int(p) for p in match.groups() if p is not None]
            return tuple(parts)
    return None


def format_version(ver: tuple[int, ...] | None) -> str | None:
    if ver is None:
        return None
    return ".".join(str(x) for x in ver)


def version_meets_min(found: tuple[int, ...] | None, minimum: tuple[int, ...] | None) -> bool:
    if minimum is None:
        return True
    if found is None:
        return False
    max_len = max(len(found), len(minimum))
    padded_found = found + (0,) * (max_len - len(found))
    padded_min = minimum + (0,) * (max_len - len(minimum))
    return padded_found >= padded_min


def probe_tool_version(binary_path: str, tool_name: str) -> str:
    """Run `<tool> --version` and return combined output (best-effort)."""
    if tool_name == "python3" and Path(binary_path).resolve() == Path(sys.executable).resolve():
        return f"Python {sys.version.split()[0]}"
    try:
        proc = subprocess.run(
            [binary_path, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return (proc.stdout + "\n" + proc.stderr).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def build_tool_requirements(
    repo_root: Path,
    enabled_skills: list[str],
    traits: dict[str, Any],
    *,
    skip_bootstrap: bool = False,
) -> list[ToolRequirement]:
    """Determine required and recommended system tools based on repo traits and enabled skills."""
    reqs: list[ToolRequirement] = [
        ToolRequirement(
            name="python3",
            level="required",
            min_version=(3, 8),
            purpose="运行 wk-kit 与内置引擎脚本",
        ),
        ToolRequirement(
            name="git",
            level="required",
            min_version=(2, 0),
            purpose="仓库状态检测、安全提交与本地忽略管理",
        ),
    ]

    if not skip_bootstrap:
        reqs.append(
            ToolRequirement(
                name="bash",
                level="required",
                min_version=(3, 2),
                purpose="执行内置治理脚手架 init_project_bootstrap.sh",
            )
        )

    if "wk-audit-cpp" in enabled_skills:
        reqs.append(
            ToolRequirement(
                name="cppcheck",
                level="recommended",
                min_version=(2, 0),
                purpose="wk-audit-cpp 静态缺陷扫描",
            )
        )
        reqs.append(
            ToolRequirement(
                name="clang-tidy",
                level="recommended",
                min_version=(12, 0),
                purpose="wk-audit-cpp AST、异常安全与并发审查",
            )
        )
        if "cmake" in traits.get("build_systems", []):
            reqs.append(
                ToolRequirement(
                    name="cmake",
                    level="recommended",
                    min_version=(3, 16),
                    purpose="生成 compile_commands.json 供 wk audit 使用",
                )
            )

    if "wk-pi-flow" in enabled_skills:
        reqs.append(
            ToolRequirement(
                name="pi",
                level="recommended",
                min_version=None,
                purpose="wk-pi-flow 委托原版 pi CLI 实施与验证",
            )
        )

    if (repo_root / ".clang-format").is_file():
        reqs.append(
            ToolRequirement(
                name="clang-format",
                level="recommended",
                min_version=None,
                purpose="执行仓库 .clang-format 格式门禁检查",
            )
        )

    return reqs


def _default_which(name: str) -> str | None:
    """Resolve binary from PATH, with `~/.local/bin/pi` fallback for `pi`."""
    found = shutil.which(name)
    if found:
        return found
    if name == "pi":
        fallback = Path.home() / ".local" / "bin" / "pi"
        if fallback.is_file() and os.access(fallback, os.X_OK):
            return str(fallback)
    return None


def run_preflight_checks(
    repo_root: Path,
    enabled_skills: list[str],
    traits: dict[str, Any],
    *,
    skip_bootstrap: bool = False,
    strict: bool = False,
    which_fn: Callable[[str], str | None] = _default_which,
    version_probe_fn: Callable[[str, str], str] = probe_tool_version,
) -> dict[str, Any]:
    """Check required and recommended system tools and return a structured report."""
    reqs = build_tool_requirements(repo_root, enabled_skills, traits, skip_bootstrap=skip_bootstrap)
    checks: list[dict[str, Any]] = []
    missing_required: list[str] = []
    outdated_required: list[str] = []
    missing_recommended: list[str] = []
    outdated_recommended: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []

    for req in reqs:
        binary_path = which_fn(req.name)
        if not binary_path:
            entry = {
                "tool": req.name,
                "level": req.level,
                "status": "missing",
                "path": None,
                "version": None,
                "min_version": format_version(req.min_version),
                "purpose": req.purpose,
            }
            checks.append(entry)
            msg = f"[{req.level}] 缺少系统工具 `{req.name}`（用途：{req.purpose}）"
            if req.level == "required":
                missing_required.append(req.name)
                errors.append(msg)
            else:
                missing_recommended.append(req.name)
                if strict:
                    errors.append(msg)
                else:
                    warnings.append(msg)
            continue

        raw_ver = version_probe_fn(binary_path, req.name)
        parsed = parse_version(raw_ver)
        meets = version_meets_min(parsed, req.min_version)
        status = "ok" if meets else "version-too-low"
        entry = {
            "tool": req.name,
            "level": req.level,
            "status": status,
            "path": binary_path,
            "version": format_version(parsed),
            "min_version": format_version(req.min_version),
            "purpose": req.purpose,
        }
        checks.append(entry)

        if not meets:
            found_str = format_version(parsed) or "unknown"
            min_str = format_version(req.min_version)
            msg = (
                f"[{req.level}] 系统工具 `{req.name}` 版本过低 "
                f"（当前 {found_str}，要求 >= {min_str}；用途：{req.purpose}）"
            )
            if req.level == "required":
                outdated_required.append(req.name)
                errors.append(msg)
            else:
                outdated_recommended.append(req.name)
                if strict:
                    errors.append(msg)
                else:
                    warnings.append(msg)

    has_errors = bool(errors)
    has_warnings = bool(warnings)
    overall_status = "error" if has_errors else ("warn" if has_warnings else "ok")

    return {
        "ok": not has_errors,
        "status": overall_status,
        "strict": strict,
        "checks": checks,
        "missing_required": missing_required,
        "outdated_required": outdated_required,
        "missing_recommended": missing_recommended,
        "outdated_recommended": outdated_recommended,
        "errors": errors,
        "warnings": warnings,
    }
