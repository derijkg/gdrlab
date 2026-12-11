---
paths:
  - "**/*.py"
---
# Python code
- Type public functions; run `gdr check` before reporting a change as done.
- New entry points that produce results use `gdr.run_cli` (manifest with git commit, params, metrics, artifacts).
- Before adding a function, check `gdr map --symbol NAME` and extend an existing one rather than writing a near-duplicate.
