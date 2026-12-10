"""Configuration, built-in engine resolution, project registry, and repo-index helpers."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from typing import Any

from wk_kit import KIT_VERSION, REPO_INDEX_WK_SCHEMA_VERSION

PACKAGE_ROOT = Path(__file__).resolve().parent
TEMPLATES_ROOT = PACKAGE_ROOT / "templates"
SKILLS_TEMPLATES_ROOT = TEMPLATES_ROOT / "skills"
DOCS_TEMPLATES_ROOT = TEMPLATES_ROOT / "docs"
OVERRIDES_TEMPLATES_ROOT = TEMPLATES_ROOT / "overrides"
BOOTSTRAP_TEMPLATES_ROOT = TEMPLATES_ROOT / "bootstrap"
ENGINES_ROOT = PACKAGE_ROOT / "engines"

ALL_PROJECT_SKILLS = ("wk-sync", "wk-commit", "wk-review", "wk-audit-cpp", "wk-perf", "wk-opti", "wk-ship")


def resolve_engine_script(engine: str, script_name: str) -> Path:
    """Resolve a built-in engine script (e.g. engine='perf', script_name='run_bench.py')."""
    return (ENGINES_ROOT / engine / script_name).resolve()


def get_registry_path() -> Path:
    """Resolve the local machine project registry path."""
    env_val = os.environ.get("WK_REGISTRY_PATH")
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (Path.home() / ".config" / "wk-kit" / "projects.json").resolve()


def load_registry() -> dict[str, Any]:
    path = get_registry_path()
    if not path.is_file():
        return {"schema_version": 1, "projects": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("projects"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"schema_version": 1, "projects": {}}


def register_project(repo_root: Path, mode: str, skills: list[str], local_only: bool) -> None:
    path = get_registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    reg = load_registry()
    reg["projects"][str(repo_root.resolve())] = {
        "kit_version": KIT_VERSION,
        "mode": mode,
        "local_only": local_only,
        "skills": sorted(skills),
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    path.write_text(json.dumps(reg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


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
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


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

    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
