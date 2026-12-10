"""Manifest management, SHA-256 3-state upgrade checks, and .git/info/exclude helpers."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
from typing import Any

from wk_kit import KIT_VERSION, MANIFEST_SCHEMA_VERSION
from wk_kit.config import OVERRIDES_TEMPLATES_ROOT, SKILLS_TEMPLATES_ROOT, atomic_write_json
from wk_kit.detect import detect_repo_traits

MANIFEST_REL = Path(".agents") / "wk-manifest.json"
EXCLUDE_START = "# >>> wk-kit managed local-only entries >>>"
EXCLUDE_END = "# <<< wk-kit managed local-only entries <<<"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def manifest_path(repo_root: Path) -> Path:
    return repo_root / MANIFEST_REL


def load_manifest(repo_root: Path) -> dict[str, Any] | None:
    path = manifest_path(repo_root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Corrupted manifest JSON at {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Invalid manifest JSON at {path}: expected top-level object.")
    return data


def save_manifest(repo_root: Path, payload: dict[str, Any]) -> Path:
    path = manifest_path(repo_root)
    atomic_write_json(path, payload)
    return path


def expected_managed_files(skills: list[str]) -> dict[str, Path]:
    """Return mapping of repo-relative path -> source template file for selected skills."""
    mapping: dict[str, Path] = {}
    for skill in sorted(set(skills)):
        src_dir = SKILLS_TEMPLATES_ROOT / skill
        if not src_dir.is_dir():
            raise ValueError(f"Unknown wk skill template: '{skill}'")
        for src_file in sorted(src_dir.rglob("*")):
            if src_file.is_file():
                rel_in_skill = src_file.relative_to(src_dir)
                target_rel = (Path(".agents") / "skills" / skill / rel_in_skill).as_posix()
                mapping[target_rel] = src_file
    overrides_readme = OVERRIDES_TEMPLATES_ROOT / "README.md"
    if overrides_readme.is_file():
        mapping[(Path(".agents") / "wk-overrides" / "README.md").as_posix()] = overrides_readme
    return mapping


def update_git_info_exclude(repo_root: Path, entries: list[str]) -> bool:
    """Insert or update a managed block in .git/info/exclude without touching .gitignore."""
    git_dir = repo_root / ".git"
    if not git_dir.is_dir():
        return False
    exclude_file = git_dir / "info" / "exclude"
    exclude_file.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude_file.read_text(encoding="utf-8") if exclude_file.is_file() else ""

    block_lines = [EXCLUDE_START, *sorted(set(entries)), EXCLUDE_END]
    block = "\n".join(block_lines) + "\n"

    if EXCLUDE_START in existing and EXCLUDE_END in existing:
        start_idx = existing.index(EXCLUDE_START)
        end_idx = existing.index(EXCLUDE_END) + len(EXCLUDE_END)
        if end_idx < len(existing) and existing[end_idx] == "\n":
            end_idx += 1
        updated = existing[:start_idx] + block + existing[end_idx:]
    else:
        sep = "\n" if existing and not existing.endswith("\n") else ""
        updated = existing + sep + block

    exclude_file.write_text(updated, encoding="utf-8")
    return True


def _classify_copy_file_state(dst: Path, latest_hash: str, prev_hash: str | None) -> str:
    """Classify a copy-mode managed file as missing, symlink, ok, outdated, or modified."""
    if dst.is_symlink():
        return "symlink"
    if not dst.exists():
        return "missing"
    cur_hash = sha256_file(dst)
    if cur_hash == latest_hash:
        return "ok"
    if prev_hash is not None and cur_hash == prev_hash:
        return "outdated"
    return "modified"


def _classify_symlink_state(dst: Path, expected_src: Path) -> str:
    """Classify a symlink-mode skill directory as missing, non-symlink, broken-symlink, outdated-symlink, or ok."""
    if not dst.exists() and not dst.is_symlink():
        return "missing"
    if not dst.is_symlink():
        return "non-symlink"
    if not dst.exists():
        return "broken-symlink"
    current_target = Path(os.readlink(dst))
    resolved = (dst.parent / current_target).resolve() if not current_target.is_absolute() else current_target.resolve()
    return "ok" if resolved == expected_src.resolve() else "outdated-symlink"


def install_or_upgrade_skills(
    repo_root: Path,
    skills: list[str],
    *,
    mode: str = "copy",
    local_only: bool = False,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Materialize or safely upgrade project-local skills with 3-state SHA-256 protection."""
    if mode not in {"copy", "symlink"}:
        raise ValueError(f"Unsupported mode '{mode}'. Expected 'copy' or 'symlink'.")

    existing_manifest = load_manifest(repo_root)
    old_files = existing_manifest.get("files", {}) if existing_manifest else {}

    actions: list[dict[str, str]] = []
    new_files_record: dict[str, dict[str, Any]] = {}
    conflicts: list[str] = []

    if mode == "symlink":
        for skill in sorted(set(skills)):
            src_dir = (SKILLS_TEMPLATES_ROOT / skill).resolve()
            if not src_dir.is_dir():
                raise ValueError(f"Unknown wk skill template: '{skill}'")
            target_dir = repo_root / ".agents" / "skills" / skill
            rel_key = (Path(".agents") / "skills" / skill).as_posix()

            state = _classify_symlink_state(target_dir, src_dir)
            if state == "ok":
                actions.append({"path": rel_key, "action": "unchanged", "detail": "symlink already up to date"})
            elif state in {"outdated-symlink", "broken-symlink"}:
                actions.append({"path": rel_key, "action": "update", "detail": f"relink -> {src_dir}"})
                if not dry_run:
                    target_dir.unlink()
                    target_dir.symlink_to(src_dir)
            elif state == "non-symlink":
                if not force:
                    conflicts.append(f"{rel_key}: exists as regular directory; re-run with --force to replace with symlink")
                    actions.append({"path": rel_key, "action": "conflict", "detail": "existing non-symlink directory"})
                    continue
                actions.append({"path": rel_key, "action": "replace", "detail": f"replace directory with symlink -> {src_dir}"})
                if not dry_run:
                    shutil.rmtree(target_dir)
                    target_dir.parent.mkdir(parents=True, exist_ok=True)
                    target_dir.symlink_to(src_dir)
            else:
                actions.append({"path": rel_key, "action": "create", "detail": f"symlink -> {src_dir}"})
                if not dry_run:
                    target_dir.parent.mkdir(parents=True, exist_ok=True)
                    target_dir.symlink_to(src_dir)

            new_files_record[rel_key] = {"type": "symlink", "target": str(src_dir)}

        # Overrides README is still a small regular file so users can edit/read locally
        ov_src = OVERRIDES_TEMPLATES_ROOT / "README.md"
        ov_rel = (Path(".agents") / "wk-overrides" / "README.md").as_posix()
        ov_dst = repo_root / ov_rel
        if not ov_dst.exists():
            actions.append({"path": ov_rel, "action": "create", "detail": "overrides readme"})
            if not dry_run:
                ov_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ov_src, ov_dst)
        new_files_record[ov_rel] = {"type": "file", "sha256": sha256_file(ov_src)}
    else:
        managed = expected_managed_files(skills)
        for rel_path, src_file in managed.items():
            dst_file = repo_root / rel_path
            new_hash = sha256_file(src_file)
            prev_entry = old_files.get(rel_path, {})
            prev_hash = prev_entry.get("sha256") if isinstance(prev_entry, dict) else None

            state = _classify_copy_file_state(dst_file, new_hash, prev_hash)
            if state == "symlink":
                if not force:
                    conflicts.append(f"{rel_path}: currently a symlink; re-run with --force to convert to copy")
                    actions.append({"path": rel_path, "action": "conflict", "detail": "existing symlink"})
                    continue
                actions.append({"path": rel_path, "action": "replace", "detail": "replace symlink with copy"})
                if not dry_run:
                    dst_file.unlink()
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_file, dst_file)
                new_files_record[rel_path] = {"type": "file", "sha256": new_hash}
                continue

            if state == "missing":
                actions.append({"path": rel_path, "action": "create", "detail": "new managed file"})
                if not dry_run:
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_file, dst_file)
                new_files_record[rel_path] = {"type": "file", "sha256": new_hash}
                continue

            if state == "ok":
                actions.append({"path": rel_path, "action": "unchanged", "detail": "up to date"})
                new_files_record[rel_path] = {"type": "file", "sha256": new_hash}
            elif state == "outdated":
                actions.append({"path": rel_path, "action": "update", "detail": "clean managed upgrade"})
                if not dry_run:
                    shutil.copy2(src_file, dst_file)
                new_files_record[rel_path] = {"type": "file", "sha256": new_hash}
            elif force:
                actions.append({"path": rel_path, "action": "overwrite", "detail": "forced overwrite of local edits"})
                if not dry_run:
                    shutil.copy2(src_file, dst_file)
                new_files_record[rel_path] = {"type": "file", "sha256": new_hash}
            else:
                conflicts.append(
                    f"{rel_path}: locally modified (hash mismatch with manifest); skipped (use --force to overwrite)"
                )
                actions.append({"path": rel_path, "action": "conflict", "detail": "locally modified, preserved"})
                # Preserve old recorded hash only if previously managed; never adopt an unmanaged local file hash
                if prev_entry:
                    new_files_record[rel_path] = prev_entry

    manifest_payload = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "kit_version": KIT_VERSION,
        "mode": mode,
        "local_only": local_only,
        "skills": sorted(set(skills)),
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "files": new_files_record,
    }

    exclude_updated = False
    if not dry_run:
        save_manifest(repo_root, manifest_payload)
        if local_only:
            exclude_entries = [
                ".agents/wk-manifest.json",
                ".agents/wk-overrides/",
                *[f".agents/skills/{skill}" for skill in sorted(set(skills))],
            ]
            exclude_updated = update_git_info_exclude(repo_root, exclude_entries)

    return {
        "kit_version": KIT_VERSION,
        "mode": mode,
        "local_only": local_only,
        "dry_run": dry_run,
        "skills": sorted(set(skills)),
        "actions": actions,
        "conflicts": conflicts,
        "exclude_updated": exclude_updated,
        "manifest": manifest_payload,
    }


def inspect_project_status(repo_root: Path, *, traits: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute drift, missing recommended skills, and per-file integrity status for an initialized repository.

    Args:
        repo_root: Repository root directory to inspect.
        traits: Optional precomputed output from ``detect_repo_traits(repo_root)`` to avoid re-scanning.

    Returns:
        Structured status dictionary. ``status`` reflects manifest/file health only and stays ``'ok'``
        when only ``missing_recommended_skills`` is non-empty.
    """
    if not repo_root.is_dir():
        return {
            "repo": str(repo_root.resolve()),
            "initialized": False,
            "status": "stale",
            "error": "repository directory does not exist",
        }

    try:
        manifest = load_manifest(repo_root)
    except ValueError as exc:
        return {
            "repo": str(repo_root.resolve()),
            "initialized": True,
            "status": "corrupted-manifest",
            "error": str(exc),
        }
    if not manifest:
        return {
            "repo": str(repo_root.resolve()),
            "initialized": False,
            "status": "uninitialized",
        }

    installed_version = str(manifest.get("kit_version", "unknown"))
    mode = str(manifest.get("mode", "copy"))
    skills = list(manifest.get("skills", []))
    recorded_files = manifest.get("files", {})

    file_states: list[dict[str, str]] = []
    has_modified = False
    has_missing = False
    has_outdated = installed_version != KIT_VERSION

    if mode == "symlink":
        for skill in skills:
            rel_key = (Path(".agents") / "skills" / skill).as_posix()
            dst = repo_root / rel_key
            expected = (SKILLS_TEMPLATES_ROOT / skill).resolve()
            state = _classify_symlink_state(dst, expected)
            if state in {"missing", "broken-symlink"}:
                has_missing = True
            elif state == "non-symlink":
                has_modified = True
            elif state == "outdated-symlink":
                has_outdated = True
            file_states.append({"path": rel_key, "state": state})
    else:
        try:
            managed = expected_managed_files(skills)
        except ValueError:
            managed = {}
        for rel_path, src_file in managed.items():
            dst = repo_root / rel_path
            latest_hash = sha256_file(src_file)
            prev_hash = recorded_files.get(rel_path, {}).get("sha256")
            state = _classify_copy_file_state(dst, latest_hash, prev_hash)
            if state == "missing":
                has_missing = True
            elif state == "outdated":
                has_outdated = True
            elif state in {"modified", "symlink"}:
                has_modified = True
            file_states.append({"path": rel_path, "state": state})

    overall = "ok"
    if has_missing:
        overall = "missing-files"
    elif has_modified:
        overall = "locally-modified"
    elif has_outdated:
        overall = "outdated"

    resolved_traits = traits if traits is not None else detect_repo_traits(repo_root)
    missing_recommended_skills = sorted(set(resolved_traits["recommended_skills"]) - set(skills))

    return {
        "repo": str(repo_root.resolve()),
        "initialized": True,
        "status": overall,
        "kit_version": installed_version,
        "latest_kit_version": KIT_VERSION,
        "mode": mode,
        "local_only": bool(manifest.get("local_only", False)),
        "skills": skills,
        "missing_recommended_skills": missing_recommended_skills,
        "files": file_states,
    }
