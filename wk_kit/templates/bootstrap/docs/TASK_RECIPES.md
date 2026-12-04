# Task Recipes

Maps common task types to observed modules, files, approvals, and verification
steps. Adapt paths and commands to repository evidence.

## Commit Gate for All Task Types

Every task must satisfy all gates in
[AGENTS.md — Commit and Change Gates](../AGENTS.md#3-commit-and-change-gates)
before committing.

## Bugfix Task

Read first: [`AGENTS.md`](../AGENTS.md), [`ARCHITECTURE.md`](../ARCHITECTURE.md),
[`VALIDATION.md`](VALIDATION.md).

Typical files: failing module, adjacent tests, related config or docs when
behavior changes.

Minimum verification:

- focused regression test covering the fix
- broader suite if shared flow is affected
- trace, log, or reproduction evidence for agent/tool routing issues

## Feature Task

Read first: [`AGENTS.md`](../AGENTS.md), [`ARCHITECTURE.md`](../ARCHITECTURE.md),
[`repo-index.json`](generated/repo-index.json).

Typical files: feature modules, tests, user-facing docs, public API comments,
and [`COMMENT_STYLE.md`](COMMENT_STYLE.md) if conventions change.

Minimum verification:

- focused tests, integration checks across module boundaries, and build check
- approval or smoke evidence when touching external tools, credentials, or services
- detected doc/comment check or manual review of parameters, returns, errors,
  ownership, lifetime, threading, cancellation, and timeout contracts

## Refactor Task

Read first: [`ARCHITECTURE.md`](../ARCHITECTURE.md) and active plans in
`docs/exec-plans/active/`.

Minimum verification:

- existing tests confirming unchanged behavior (plus broader checks if wiring moved)
- architecture and `repo-index.json` updates when boundaries or entrypoints change

## Perf Task

Read first: [`ARCHITECTURE.md`](../ARCHITECTURE.md), [`VALIDATION.md`](VALIDATION.md).

Minimum verification:

- before-and-after benchmark evidence using repository-backed commands
- correctness regression checks

## Docs or Analysis Task

Read first: [`AGENTS.md`](../AGENTS.md) and relevant files under `docs/`.

Minimum verification:

- check relative links, paths, and documented commands against repository facts
- run repo checks only when workflow guidance or generated files changed

## Agent Workflow Task

Use for changes to prompts, skills, tool/MCP wiring, evals, traces, generated
context, or AGENTS governance.

Read first: [`AGENTS.md`](../AGENTS.md), [`ARCHITECTURE.md`](../ARCHITECTURE.md),
[`VALIDATION.md`](VALIDATION.md), [`repo-index.json`](generated/repo-index.json),
and observed agent/automation config.

Minimum verification:

- verify generated docs and structured files parse cleanly
- run detected eval, trace, smoke, or focused validation commands when present;
  otherwise retain `TODO: confirm eval or trace workflow`
- record approval evidence for destructive, credentialed, networked, or
  production-affecting operations

Delegation notes:

- split parallel work by disjoint modules or files with explicit read/write scope
- merge results through an active plan in `docs/exec-plans/active/` before finalizing

<!-- snippet:agents-docs -->
