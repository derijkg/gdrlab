# gdrlab

Run provenance (`run_cli`, `RunSession`), run comparison (`gdrlab runs/diff/replay`), data audits (`gdrlab audit`) and
workspace scaffolding (`gdrlab init`). Depends on gdr (separate repo, `../gdr`) for `gdr.core` (cli, config, paths, repro)
and `gdr.tools.tabular`.

## Environment
- A Python 3.10+ env with `python -m pip install -e ../gdr` then `python -m pip install -e ".[dev]"`. In bash call the env's
  python directly (`conda activate` may not work).
- Verify with `gdr check` (ruff + pyright + pytest, failures only).

## Layout
- `src/gdrlab/`: `workflow.py` (RunSession, run_cli), `logger.py`, `runs.py`, `workspace.py` (init/doctor), `claude_init.py` +
  `templates/`, `auditkit/`, `main.py` (lazy registry for the `gdrlab` command)
- `tests/`: pytest; fixtures are generated in `tmp_path`

## Do not
- Change `gdr.core` from here: it lives in the gdr repo, and the Claude Code plugin depends on it staying stdlib-only.
