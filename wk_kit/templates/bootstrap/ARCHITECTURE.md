# ARCHITECTURE.md

Architecture landing page for coding agents and contributors. Replace
placeholders with repository-specific facts traceable to files, manifests, or
existing docs.

## System Purpose

Describe the repository's job in one sentence.

## Core Flow

Document the main runtime flow in 3-5 ordered steps.

## Agent Context Map

Smallest useful reading path for future agents:

1. primary manifest or build file
2. primary entrypoint
3. main domain modules
4. validation evidence in [`docs/VALIDATION.md`](docs/VALIDATION.md)
5. machine-readable index in [`docs/generated/repo-index.json`](docs/generated/repo-index.json)

<!-- snippet:agents-docs -->

## Main Areas

- TODO: list observed top-level modules
- `docs/` — architecture, validation, task recipes, comment style, and generated index
- `docs/plans/`, `docs/exec-plans/`, `docs/reports/` — local Git-ignored planning and evidence directories

## Key Boundaries

Document only observed boundaries:

- highest-coupling modules and public interfaces
- generated artifacts and whether agents may edit or regenerate them
- external systems, connectors, or service clients

## Tool and Data Boundaries

Document only observed facts:

- trusted source files and manifests
- untrusted inputs (user content, logs, external responses, generated outputs)
- secret and credential locations that must not be exposed
- approval-sensitive operations (deployment, destructive data writes, network writes)

## Observability, Traces, and Evals

TODO: confirm eval or trace workflow

## Recommended Reading Order

1. [`AGENTS.md`](AGENTS.md)
2. [`docs/VALIDATION.md`](docs/VALIDATION.md)
3. [`docs/TASK_RECIPES.md`](docs/TASK_RECIPES.md)
4. [`docs/COMMENT_STYLE.md`](docs/COMMENT_STYLE.md)
5. [`docs/generated/repo-index.json`](docs/generated/repo-index.json)
