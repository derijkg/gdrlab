---
paths:
  - "**/*.py"
---
# Python code
- Type public functions; run `sparing check` before reporting a change as done.
- New entry points that produce results use `gdrlab.run_cli` (manifest with git commit, params, metrics, artifacts).
- Before adding a function, check `sparing map --symbol NAME` and extend an existing one rather than writing a near-duplicate.