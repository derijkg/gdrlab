---
paths:
  - "tests/**"
---
# Tests
- Never weaken an assertion or add a skip to make a test pass; fix the code, or say why the expectation was wrong.
- Test behaviour through public functions; write files only under `tmp_path`.
- Run focused: `sparing check --no-pyright --pytest-args "tests/test_x.py -k name"`.
