- <!-- gate:clang-format --> **MUST (`.clang-format`):** after final edits,
  format every C/C++ source and header intended for the commit using the
  verified repository-owned wrapper or `clang-format` command recorded in
  [`docs/VALIDATION.md`](docs/VALIDATION.md), review the diff, and rerun
  affected validation. If no usable formatter is available, block the commit
  and report the blocker.
