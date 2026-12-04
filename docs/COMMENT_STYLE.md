# Source Comment Style

Source-comment and public API documentation contract for this repository. Adapt
to observed languages, formatter behavior, and existing conventions; do not
claim automated enforcement without a verified command in
[`VALIDATION.md`](VALIDATION.md).

## Language and Content

- Use the prose language established by nearby public APIs and project docs;
  keep identifiers, library names, and protocol terms in canonical spelling.
- Describe observable behavior and contracts rather than restating declarations
  or narrating individual statements.
- Document parameters, return values, escaping errors, units, valid ranges,
  sentinel values, default behavior, ownership, and lifetime when applicable.
- Keep comments synchronized whenever behavior or an API contract changes.

Asynchronous and concurrent public APIs must also document applicable parts of
their operational contract:

- suspension conditions;
- call and resume thread, executor, event loop, or runtime affinity;
- ownership and lifetime of references, pointers, callbacks, frames, and handles;
- cancellation and timeout behavior and result representation;
- error delivery channel (return values, exceptions, callbacks, or stored state);
- concurrency guarantees and non-thread-safe operations.

## Coverage and Boundaries

- Document every public API surface (types, functions, methods, constants, and
  extension points) using the repository's observed language-native doc style.
- Do not duplicate full public API docs in implementation files.
- Preserve third-party comment styles unless the task explicitly modifies
  third-party code.

## Python Conventions

- Follow observed PEP 257 triple-quoted docstrings for modules, classes, and
  public functions/methods in `wk_kit/`, paired with `from __future__ import annotations`
  type annotations.
- Keep docstrings concise and focused on contracts (arguments, return types,
  side effects, exit codes, and error conditions).

## Implementation Comments

Explain non-obvious intent, invariants, state transitions, race handling,
memory ordering, protocol requirements, and safety reasoning. Place short
comments immediately before the code whose reasoning they preserve.

## Validation

Record repository-backed formatter, comment, doc, or lint commands in
[`VALIDATION.md`](VALIDATION.md) and follow commit gates in
[AGENTS.md](../AGENTS.md#3-commit-and-change-gates). When no automated check
exists, perform manual review to verify that API contracts match implementation
and tests without promising unsupported safety or concurrency guarantees.
