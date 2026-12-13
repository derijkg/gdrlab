---
paths:
  - "data/**"
  - "**/*.ipynb"
  - "**/*.{csv,tsv,parquet,jsonl,feather}"
---
# Data and notebooks
- Look before loading: `sparing peek PATH`; add `--stats` before writing cleaning or casting code.
- `data/raw/` is immutable: never edit or overwrite it. Derived data goes under `outputs/` through a run.
- Every cleaning step logs rows in, rows out, and why rows were dropped.
- Read notebooks with `sparing peek NOTEBOOK.ipynb`; move reusable logic into `src/` or `scripts/`.
