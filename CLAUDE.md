# gdrlab

Run provenance (`run_cli`, `RunSession`), run comparison (`gdrlab runs/diff/replay`), data audits (`gdrlab audit`),
tabular cleaning (`gdrlab table`), codebase export (`gdrlab export`) and scaffolding (`gdrlab init`). Standalone: it
does not import sparing (the Claude Code plugin, `../gdr`); only `claude_init.py` looks for it, optionally.

## Environment
- A Python 3.10+ env with `python -m pip install -e ".[dev]"`. In bash call the env's python directly (`conda activate`
  may not work).
- Verify with `sparing check` (ruff + pyright + pytest, failures only) when the sparing plugin is enabled; otherwise
  `python -m ruff check`, `python -m pyright`, `python -m pytest -q --tb=short`.

## Layout
- `src/gdrlab/`: `core/` (cli binding with run hooks, config files, paths, repro), `workflow.py` (RunSession, run_cli),
  `logger.py`, `runs.py`, `workspace.py` (init/doctor), `claude_init.py` + `templates/`, `auditkit/`, `tools/` (export,
  tabular), `main.py` (lazy registry for the `gdrlab` command)
- `tests/`: pytest; fixtures are generated in `tmp_path`
- `examples/demo_pipeline.py`: end-to-end run_cli demo; its runs land in `outputs/` (ignored)

## Do not
- Edit `templates/claude/*` expecting it to apply here: those files are what `gdrlab init --claude` writes into other
  projects.
