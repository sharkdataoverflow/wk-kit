# Validation Guide

Every command listed here must be backed by a manifest, script, Makefile,
README, CI config, or existing repository doc. Never claim a check was run
unless you actually executed it.

## Standard Validation

Preferred full validation:

```bash
TODO: confirm validation command
```

## Narrow Changes

Start with targeted checks for the touched module, then escalate to full
validation when shared behavior or interfaces are affected.

## Agent, Tool, and Eval Evidence

When changing agent behavior, tool wiring, generated outputs, or
approval-sensitive workflows, record the narrowest supported evidence (trace,
eval, smoke check, or manual approval record):

```text
TODO: confirm eval or trace workflow
```

## Documentation and Commit Verification

- For commit-message, pre-commit formatting, governance-file sync, and
  plan-exclusion gates, follow
  [AGENTS.md — Commit and Change Gates](../AGENTS.md#3-commit-and-change-gates).
- For public API or source-comment changes, run only repository-backed
  formatter, lint, or doc checks; otherwise record a manual review against
  [`COMMENT_STYLE.md`](COMMENT_STYLE.md).
- Do not claim completion without fresh verification evidence from the relevant
  commands.
