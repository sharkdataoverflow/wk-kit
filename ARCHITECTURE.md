# ARCHITECTURE.md

Architecture landing page for coding agents and contributors, grounded in
observed files and manifests in `wk-kit`.

## System Purpose

`wk-kit` is a zero-dependency Python CLI (`wk`) that initializes, synchronizes,
upgrades, and validates unified engineering workflow governance docs,
project-local skills (`.agents/skills/wk-*`), C/C++ static audit runs, and
performance benchmarks across repositories.

## Core Flow

1. `wk_kit/cli.py` parses subcommands (`init`, `upgrade`, `status`, `sync`,
   `audit`, `perf`, `validate`, `template`) and dispatches to
   `wk_kit/commands/*_cmd.py`.
2. `wk_kit/preflight.py` and `wk_kit/detect.py` verify required/recommended
   system tools and detect target repository languages and build systems.
3. `wk_kit/manifest.py` and `wk_kit/config.py` materialize or hash-safely
   upgrade managed skills (`.agents/skills/wk-*`), update
   `.agents/wk-manifest.json`, maintain the `wk` section of
   `docs/generated/repo-index.json`, and update the local project registry
   (`~/.config/wk-kit/projects.json` or `WK_REGISTRY_PATH`).
4. Self-contained execution engines under `wk_kit/engines/{bootstrap,audit,perf}`
   run deterministic bootstrap checks, C/C++ static analysis, and benchmark
   sampling/comparison, storing outputs under `docs/reports/`.
5. `wk_kit/docs_contract.py` validates report YAML Frontmatter, 6-section
   structure, execution plan cards (`docs/exec-plans/active/`), and kit drift.

## Agent Context Map

Smallest useful reading path for future agents:

1. primary manifest: [`pyproject.toml`](pyproject.toml) and [`README.md`](README.md)
2. primary entrypoint: [`wk_kit/cli.py`](wk_kit/cli.py)
3. main domain modules: `wk_kit/commands/`, `wk_kit/engines/`, `wk_kit/templates/`, `wk_kit/docs_contract.py`, `wk_kit/manifest.py`, `wk_kit/preflight.py`
4. validation evidence in [`docs/VALIDATION.md`](docs/VALIDATION.md)
5. machine-readable index in [`docs/generated/repo-index.json`](docs/generated/repo-index.json)

## Main Areas

- `wk_kit/` — core Python package (`cli.py`, `config.py`, `detect.py`, `docs_contract.py`, `manifest.py`, `preflight.py`)
- `wk_kit/commands/` — thin CLI subcommand handlers (`init`, `upgrade`, `status`, `sync`, `audit`, `perf`, `validate`)
- `wk_kit/engines/` — self-contained execution engines (`bootstrap/`, `audit/`, `perf/`)
- `wk_kit/templates/` — packaged static templates for bootstrap governance docs, unified report/plan envelopes, overrides, and project skills
- `tests/` — `unittest` suite covering docs contracts, preflight checks, init/upgrade hash protection, and end-to-end lifecycle
- `.agents/` — managed project-local skills (`wk-commit`, `wk-opti`, `wk-perf`, `wk-pi-flow`, `wk-review`, `wk-ship`, `wk-sync`), `.agents/wk-manifest.json`, and `.agents/wk-overrides/`
- `docs/` — architecture, validation, task recipes, comment style, and generated index
- `docs/plans/`, `docs/exec-plans/`, `docs/reports/` — local Git-ignored planning and evidence directories

## Key Boundaries

- **CLI vs. engines**: `wk_kit/cli.py` and `wk_kit/commands/` orchestrate flags, paths, and exit codes while delegating execution to `wk_kit/engines/` and contract checks to `wk_kit/docs_contract.py`.
- **Templates vs. materialized skills**: edit canonical skill templates under `wk_kit/templates/skills/` rather than hand-editing `.agents/skills/wk-*`; put repo-specific rules in `.agents/wk-overrides/`.
- **Generated index**: `wk sync` refreshes the `wk` configuration block in `docs/generated/repo-index.json`; other repository metadata fields are maintained alongside structural changes.
- **Zero third-party dependencies**: runtime code relies only on the Python >= 3.8 standard library (`pyproject.toml`).

## Tool and Data Boundaries

- **Trusted source files**: `pyproject.toml`, `README.md`, `wk_kit/**`, `tests/**`, and checked-in governance docs.
- **Untrusted inputs**: target repository contents, external tool outputs (`git`, `cppcheck`, `clang-tidy`, `cmake`, benchmark targets), and generated reports.
- **Local state outside the repo**: project registry at `~/.config/wk-kit/projects.json` (overridable via `WK_REGISTRY_PATH`) and scratch dir `/tmp/wk-wk-kit`.
- **Approval-sensitive operations**: `wk upgrade --force` overwriting locally edited managed files, executing arbitrary benchmark commands via `wk perf`, and destructive Git operations.

## Observability, Traces, and Evals

- `wk sync .` emits structured JSON covering kit drift and `check_bootstrap.py` results.
- `wk validate --expect-clean-repo` (and `--report <path>` / `--plan <path>`) checks kit drift, report Frontmatter/6-section contracts, and `docs/exec-plans/active/` cards.
- `python3 -m unittest discover -s tests -v` verifies end-to-end and unit contracts.

## Recommended Reading Order

1. [`AGENTS.md`](AGENTS.md)
2. [`docs/VALIDATION.md`](docs/VALIDATION.md)
3. [`docs/TASK_RECIPES.md`](docs/TASK_RECIPES.md)
4. [`docs/COMMENT_STYLE.md`](docs/COMMENT_STYLE.md)
5. [`docs/generated/repo-index.json`](docs/generated/repo-index.json)
