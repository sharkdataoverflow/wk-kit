# Validation Guide

Every command listed here is backed by `pyproject.toml`, `tests/`, or the `wk`
CLI in this repository. Never claim a check was run unless you actually
executed it.

## Standard Validation

Preferred full validation:

```bash
python3 -m unittest discover -s tests -v
wk sync .
```

## Narrow Changes

Start with targeted unit test modules for the touched area, then run the full
test suite and `wk sync .` when shared behavior, templates, or interfaces are
affected:

```bash
python3 -m unittest tests.test_docs_contract -v
python3 -m unittest tests.test_preflight -v
python3 -m unittest tests.test_init_and_upgrade -v
python3 -m unittest tests.test_robustness -v
python3 -m unittest tests.test_perf_engines -v
python3 -m unittest tests.test_commands_and_contracts -v
python3 -m unittest tests.test_end_to_end -v
```

## Agent, Tool, and Eval Evidence

When changing agent behavior, skill templates, governance docs, generated
outputs, or contract checks, record fresh output from the narrowest supported
checks:

```bash
wk sync .
wk validate --expect-clean-repo
# When validating specific reports or active plan cards:
# wk validate --report <path> --plan <path>
python3 -m unittest discover -s tests -v
```

## Documentation and Commit Verification

- For commit-message, governance-file sync, and plan-exclusion gates, follow
  [AGENTS.md — Commit and Change Gates](../AGENTS.md#3-commit-and-change-gates).
- No standalone Python formatter or linter is configured in `pyproject.toml`;
  for public API or source-comment changes, perform a manual review against
  [`COMMENT_STYLE.md`](COMMENT_STYLE.md).
- Do not claim completion without fresh verification evidence from the relevant
  commands.
