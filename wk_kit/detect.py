"""Lightweight repository trait detection for conditional project skill installation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

CPP_EXTENSIONS = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}
SKIP_DIRS = {".git", ".agents", "build", "dist", "node_modules", ".venv", "venv", "__pycache__", "target"}
COMMON_EXCLUDE_DIRS = ("third_party", "vendor", "external", "deps", "submodules")
BENCH_DIR_NAMES = ("benchmarks", "benchmark", "perf", "performance", "benches")


def detect_repo_traits(repo_root: Path) -> dict[str, Any]:
    """Inspect repository root and shallow source tree to classify languages, build tools, and skill switches."""
    languages: set[str] = set()
    build_systems: list[str] = []
    suggested_excludes: list[str] = []
    has_cpp = False
    has_benchmarks = False

    if (repo_root / "CMakeLists.txt").is_file():
        build_systems.append("cmake")
        has_cpp = True
        languages.add("cpp")
    if (repo_root / "Makefile").is_file() or (repo_root / "GNUmakefile").is_file():
        build_systems.append("make")
    if (repo_root / "meson.build").is_file():
        build_systems.append("meson")
    if (repo_root / "pyproject.toml").is_file() or (repo_root / "setup.py").is_file():
        build_systems.append("python")
        languages.add("python")
    if (repo_root / "go.mod").is_file():
        build_systems.append("go")
        languages.add("go")
    if (repo_root / "Cargo.toml").is_file():
        build_systems.append("cargo")
        languages.add("rust")
    if (repo_root / "package.json").is_file():
        build_systems.append("node")
        languages.add("javascript")

    for name in COMMON_EXCLUDE_DIRS:
        if (repo_root / name).is_dir():
            suggested_excludes.append(name)

    for bench_name in BENCH_DIR_NAMES:
        if (repo_root / bench_name).is_dir():
            has_benchmarks = True
            break

    # Bounded shallow walk (depth <= 3, max 400 files) for C/C++ files and benchmark files
    scanned = 0
    for path in repo_root.rglob("*"):
        if scanned >= 400:
            break
        try:
            rel = path.relative_to(repo_root)
        except ValueError:
            continue
        if len(rel.parts) > 3:
            continue
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.is_file():
            scanned += 1
            suffix = path.suffix.lower()
            if suffix in CPP_EXTENSIONS:
                has_cpp = True
                languages.add("cpp" if suffix in {".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx"} else "c")
            elif suffix == ".py":
                languages.add("python")
            elif suffix == ".go":
                languages.add("go")
            elif suffix == ".rs":
                languages.add("rust")
            lower_name = path.name.lower()
            if "bench" in lower_name or lower_name.startswith("perf_"):
                has_benchmarks = True

    default_build_mode = "release"
    if languages == {"python"} or languages == {"javascript"}:
        default_build_mode = "interpreted"

    recommended_skills = ["wk-sync", "wk-commit", "wk-review", "wk-perf", "wk-opti", "wk-ship"]
    if has_cpp:
        recommended_skills.append("wk-audit-cpp")

    return {
        "languages": sorted(languages),
        "build_systems": build_systems,
        "has_cpp": has_cpp,
        "has_benchmarks": has_benchmarks,
        "suggested_excludes": suggested_excludes,
        "default_build_mode": default_build_mode,
        "recommended_skills": sorted(recommended_skills),
    }
