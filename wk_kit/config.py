"""Configuration, built-in engine resolution, project registry, and repo-index helpers."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any

from wk_kit import KIT_VERSION, REPO_INDEX_WK_SCHEMA_VERSION

PACKAGE_ROOT = Path(__file__).resolve().parent
TEMPLATES_ROOT = PACKAGE_ROOT / "templates"
SKILLS_TEMPLATES_ROOT = TEMPLATES_ROOT / "skills"
DOCS_TEMPLATES_ROOT = TEMPLATES_ROOT / "docs"
OVERRIDES_TEMPLATES_ROOT = TEMPLATES_ROOT / "overrides"
BOOTSTRAP_TEMPLATES_ROOT = TEMPLATES_ROOT / "bootstrap"
ENGINES_ROOT = PACKAGE_ROOT / "engines"

ALL_PROJECT_SKILLS = ("wk-sync", "wk-commit", "wk-review", "wk-audit-cpp", "wk-perf", "wk-opti", "wk-ship", "wk-pi-flow")


def resolve_engine_script(engine: str, script_name: str) -> Path:
    """Resolve a built-in engine script (e.g. engine='perf', script_name='run_bench.py')."""
    return (ENGINES_ROOT / engine / script_name).resolve()


def get_registry_path() -> Path:
    """Resolve the local machine project registry path."""
    env_val = os.environ.get("WK_REGISTRY_PATH")
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (Path.home() / ".config" / "wk-kit" / "projects.json").resolve()


def atomic_write_json(path: Path, payload: Any, *, mode: int | None = None) -> None:
    """Atomically write JSON to path via a sibling temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            try:
                os.chmod(tmp_path, mode)
            except OSError:
                pass
        elif path.exists():
            try:
                os.chmod(tmp_path, path.stat().st_mode & 0o777)
            except OSError:
                pass
        elif os.name != "nt":
            try:
                cur_umask = os.umask(0o022)
                os.umask(cur_umask)
                os.chmod(tmp_path, 0o666 & ~cur_umask)
            except OSError:
                pass
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def load_registry() -> dict[str, Any]:
    path = get_registry_path()
    if not path.is_file():
        return {"schema_version": 1, "projects": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Corrupted project registry JSON at {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("projects"), dict):
        raise ValueError(f"Invalid project registry structure at {path}: expected object with 'projects' mapping.")
    return data


def save_registry(reg: dict[str, Any]) -> Path:
    """Atomically persist the local project registry with user-only permissions."""
    path = get_registry_path()
    atomic_write_json(path, reg, mode=0o600)
    return path


def register_project(repo_root: Path, mode: str, skills: list[str], local_only: bool) -> None:
    reg = load_registry()
    reg["projects"][str(repo_root.resolve())] = {
        "kit_version": KIT_VERSION,
        "mode": mode,
        "local_only": local_only,
        "skills": sorted(skills),
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    save_registry(reg)


def prune_stale_projects(*, dry_run: bool = False) -> list[str]:
    """Remove registered project entries whose directories no longer exist."""
    reg = load_registry()
    projects = reg.get("projects", {})
    stale = sorted(p for p in projects.keys() if not Path(p).is_dir())
    if stale and not dry_run:
        for key in stale:
            projects.pop(key, None)
        save_registry(reg)
    return stale


def get_git_head(repo_root: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def make_run_id(repo_root: Path) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    head = get_git_head(repo_root) or "nogit"
    return f"{ts}-{head}"


def repo_index_path(repo_root: Path) -> Path:
    return repo_root / "docs" / "generated" / "repo-index.json"


def load_repo_index(repo_root: Path) -> dict[str, Any]:
    path = repo_index_path(repo_root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Corrupted repo-index JSON at {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Invalid repo-index JSON at {path}: expected top-level object.")
    return data


def get_wk_cfg(repo_root: Path) -> dict[str, Any]:
    """Return the 'wk' configuration block from docs/generated/repo-index.json, or an empty dict."""
    wk_cfg = load_repo_index(repo_root).get("wk")
    return wk_cfg if isinstance(wk_cfg, dict) else {}


def upsert_repo_index_wk(
    repo_root: Path,
    *,
    mode: str,
    local_only: bool,
    enabled_skills: list[str],
    traits: dict[str, Any],
) -> Path:
    """Merge or create the 'wk' block inside docs/generated/repo-index.json without clobbering existing fields."""
    path = repo_index_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = load_repo_index(repo_root)
    existing_wk = data.get("wk") if isinstance(data.get("wk"), dict) else {}

    repo_slug = repo_root.resolve().name
    default_scratch = f"/tmp/wk-{repo_slug}"

    existing_audit = existing_wk.get("audit") if isinstance(existing_wk.get("audit"), dict) else {}
    existing_perf = existing_wk.get("perf") if isinstance(existing_wk.get("perf"), dict) else {}

    audit_block = {
        "compile_db": existing_audit.get("compile_db") or f"{default_scratch}/build/compile_commands.json",
        "exclude_paths": existing_audit.get("exclude_paths", traits.get("suggested_excludes", [])),
        "default_profile": existing_audit.get("default_profile", "default,exception"),
    }
    perf_block = {
        "default_build_mode": existing_perf.get("default_build_mode") or traits.get("default_build_mode", "release"),
        "smoke_test_cmd": existing_perf.get("smoke_test_cmd"),
        "full_test_cmd": existing_perf.get("full_test_cmd"),
        "bench_cmds": existing_perf.get("bench_cmds", {}),
    }

    data["wk"] = {
        "schema_version": REPO_INDEX_WK_SCHEMA_VERSION,
        "kit_version": KIT_VERSION,
        "mode": mode,
        "local_only": local_only,
        "enabled_skills": sorted(enabled_skills),
        "paths": {
            "manifest": ".agents/wk-manifest.json",
            "overrides_dir": ".agents/wk-overrides",
            "plans_active": "docs/exec-plans/active",
            "plans_completed": "docs/exec-plans/completed",
            "reports_root": "docs/reports",
            "scratch_root": existing_wk.get("paths", {}).get("scratch_root", default_scratch),
        },
        "detected": {
            "languages": traits.get("languages", []),
            "build_systems": traits.get("build_systems", []),
            "has_cpp": bool(traits.get("has_cpp", False)),
            "has_benchmarks": bool(traits.get("has_benchmarks", False)),
        },
        "audit": audit_block,
        "perf": perf_block,
    }

    atomic_write_json(path, data)
    return path
