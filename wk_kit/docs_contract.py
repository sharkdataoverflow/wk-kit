"""Unified Document Envelope: YAML frontmatter parser, 6-section report validator, and exec-plan card validator."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

VALID_DOC_TYPES = {"audit-report", "perf-report", "bootstrap-report", "review-report", "exec-plan"}
VALID_WORKFLOWS = {"wk-init", "wk-sync", "wk-commit", "wk-review", "wk-audit-cpp", "wk-perf", "wk-opti", "wk-ship", "wk-pi-flow"}
VALID_REPORT_STATUSES = {"completed", "success", "not-proven", "regressed", "failed", "blocked"}
VALID_PLAN_KINDS = {"defect", "perf", "tech-debt", "governance", "feature", "refactor"}
VALID_PLAN_PRIORITIES = {"P0", "P1", "P2"}
VALID_PLAN_STATUSES = {
    "proposed",
    "selected",
    "baseline-ready",
    "in-progress",
    "completed",
    "success",
    "not-proven",
    "regressed",
    "failed",
    "blocked",
    "deferred",
}
VALID_EVIDENCE_LEVELS = {"hypothesis", "measured"}

REQUIRED_FRONTMATTER_KEYS = (
    "schema_version",
    "doc_type",
    "workflow",
    "run_id",
    "repo_head",
    "scope",
    "status",
)

REQUIRED_REPORT_SECTIONS = (
    "目标与范围",
    "环境与覆盖基线",
    "核心证据与结论",
    "变更与执行记录",
    "风险、限制与回滚",
    "复现命令与后续计划",
)

REQUIRED_PLAN_KEYS = (
    "schema_version",
    "doc_type",
    "id",
    "title",
    "kind",
    "priority",
    "scope",
    "evidence_level",
    "status",
    "rollback",
)

FORBIDDEN_VAGUE_PHRASES = (
    "应该快了",
    "看起来有提升",
    "大概率没问题",
    "先这样",
)

PLACEHOLDER_RE = re.compile(
    r"<(?:command|repo-command|path-or-module|TODO-ID|run-id|repo-head|metric|value)>",
    re.IGNORECASE,
)


def parse_frontmatter(markdown: str) -> tuple[dict[str, Any] | None, str]:
    """Parse simple flat/nested YAML frontmatter without third-party dependencies."""
    lines = markdown.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, markdown
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, markdown

    fm: dict[str, Any] = {}
    current_parent: str | None = None
    for raw in lines[1:end_idx]:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.startswith("  ") and current_parent:
            stripped = raw.strip()
            if stripped.startswith("- "):
                if not isinstance(fm.get(current_parent), list):
                    fm[current_parent] = []
                fm[current_parent].append(_clean_scalar(stripped[2:]))
            elif ":" in stripped:
                k, v = stripped.split(":", 1)
                if not isinstance(fm.get(current_parent), dict):
                    fm[current_parent] = {}
                fm[current_parent][k.strip()] = _clean_scalar(v)
            continue
        if ":" in raw:
            k, v = raw.split(":", 1)
            key = k.strip()
            val = v.strip()
            if not val:
                fm[key] = {}
                current_parent = key
            else:
                fm[key] = _clean_scalar(val)
                current_parent = None

    body = "\n".join(lines[end_idx + 1 :])
    return fm, body


def _clean_scalar(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        return val[1:-1]
    if len(val) >= 2 and val[0] == "`" and val[-1] == "`":
        return val[1:-1]
    return val


def validate_unified_report(report_path: Path) -> tuple[list[str], list[str], dict[str, Any]]:
    """Validate a unified wk report (YAML frontmatter + 6 canonical sections)."""
    errors: list[str] = []
    warnings: list[str] = []
    if not report_path.is_file():
        return [f"Report file not found: {report_path}"], warnings, {}

    text = report_path.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(text)
    if fm is None:
        errors.append("Report missing YAML frontmatter block ('---' ... '---').")
        return errors, warnings, {}

    for key in REQUIRED_FRONTMATTER_KEYS:
        val = fm.get(key)
        if not val:
            errors.append(f"Frontmatter missing required non-empty key: '{key}'.")

    doc_type = str(fm.get("doc_type", ""))
    if doc_type and doc_type not in VALID_DOC_TYPES - {"exec-plan"}:
        errors.append(
            f"Frontmatter doc_type '{doc_type}' invalid for report "
            f"(expected one of {sorted(VALID_DOC_TYPES - {'exec-plan'})})."
        )

    workflow = str(fm.get("workflow", ""))
    if workflow and workflow not in VALID_WORKFLOWS:
        errors.append(f"Frontmatter workflow '{workflow}' invalid (expected one of {sorted(VALID_WORKFLOWS)}).")

    status = str(fm.get("status", ""))
    if status and status not in VALID_REPORT_STATUSES:
        errors.append(f"Frontmatter status '{status}' invalid (expected one of {sorted(VALID_REPORT_STATUSES)}).")

    headings = [line.strip() for line in body.splitlines() if line.startswith("## ")]
    for sec in REQUIRED_REPORT_SECTIONS:
        if not any(sec in h for h in headings):
            errors.append(f"Report missing canonical section heading containing '{sec}'.")

    if PLACEHOLDER_RE.search(text):
        errors.append("Report contains unrendered template placeholder (e.g. <command> or <run-id>).")

    for phrase in FORBIDDEN_VAGUE_PHRASES:
        if phrase in body:
            errors.append(f"Report contains forbidden vague conclusion phrase: '{phrase}'.")

    return errors, warnings, {"frontmatter": fm, "section_count": len(headings)}


def validate_exec_plan_card(plan_path: Path) -> tuple[list[str], list[str], dict[str, Any]]:
    """Validate a unified execution plan / TODO card under docs/exec-plans/."""
    errors: list[str] = []
    warnings: list[str] = []
    if not plan_path.is_file():
        return [f"Exec-plan file not found: {plan_path}"], warnings, {}

    text = plan_path.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(text)
    if fm is None:
        errors.append("Exec-plan card missing YAML frontmatter block.")
        return errors, warnings, {}

    for key in REQUIRED_PLAN_KEYS:
        if not fm.get(key):
            errors.append(f"Exec-plan frontmatter missing required non-empty key: '{key}'.")

    if str(fm.get("doc_type", "")) != "exec-plan":
        errors.append(f"Exec-plan doc_type must be 'exec-plan', got '{fm.get('doc_type')}'.")

    kind = str(fm.get("kind", ""))
    if kind and kind not in VALID_PLAN_KINDS:
        errors.append(f"Invalid plan kind '{kind}' (allowed: {sorted(VALID_PLAN_KINDS)}).")

    priority = str(fm.get("priority", ""))
    if priority and priority not in VALID_PLAN_PRIORITIES:
        errors.append(f"Invalid plan priority '{priority}' (allowed: {sorted(VALID_PLAN_PRIORITIES)}).")

    ev_level = str(fm.get("evidence_level", ""))
    if ev_level and ev_level not in VALID_EVIDENCE_LEVELS:
        errors.append(f"Invalid evidence_level '{ev_level}' (allowed: {sorted(VALID_EVIDENCE_LEVELS)}).")

    status = str(fm.get("status", ""))
    if status and status not in VALID_PLAN_STATUSES:
        errors.append(f"Invalid plan status '{status}' (allowed: {sorted(VALID_PLAN_STATUSES)}).")

    if kind == "perf" and status in {"in-progress", "success", "not-proven", "regressed"} and ev_level != "measured":
        errors.append(f"Perf plan in status '{status}' requires evidence_level='measured' (got '{ev_level}').")

    if PLACEHOLDER_RE.search(text):
        errors.append("Exec-plan card contains unrendered template placeholder.")

    if not body.strip():
        warnings.append("Exec-plan card body is empty; add evidence, target metrics, and validation steps.")

    return errors, warnings, {"frontmatter": fm}
