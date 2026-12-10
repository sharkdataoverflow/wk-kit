"""Git scope collection, path boundary helpers, and stale build input checks for C/C++ static audits."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Optional

HEADER_EXTENSIONS = frozenset({".h", ".hh", ".hpp", ".hxx", ".inl"})
BUILD_FILE_NAMES = frozenset({"CMakeLists.txt", "meson.build", "Makefile", "BUILD", "BUILD.bazel"})


def is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def is_excluded_path(path: Path, exclusions: list[Path]) -> bool:
    return any(path == prefix or is_within(path, prefix) for prefix in exclusions)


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
        raise ValueError(
            f"invalid --changed-since revision '{rev}': must be a non-empty Git revision not starting with '-'"
        )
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
        raise ValueError(
            f"invalid --commit revision '{rev}': must be a non-empty Git commit revision not starting with '-'"
        )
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
