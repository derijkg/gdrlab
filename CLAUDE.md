# gdr

Personal toolbench: the `gdr` Python package (token-cheap CLI tools: peek, check, map, scripts, handoff, run provenance)
and the Claude Code plugin in `claude/` that makes Claude use them. Single user; installed editable in other projects.

## Environment
- Conda env `gdr`. In bash call `C:/Users/User/miniconda3/envs/gdr/python.exe` directly (`conda activate` may not work).
- `gdr` below means `C:/Users/User/miniconda3/envs/gdr/python.exe -m gdr`.
- Verify with `gdr check` (ruff + pyright + pytest, failures only); narrow with `--paths` or `--pytest-args`.

## Layout
- `claude/`: the plugin (hooks/, skills/, agents/); marketplace manifest in `.claude-plugin/`
- `examples/`: demo pipeline using `gdr.run_cli`
- `src/gdr/`: `core/` (cli binding, config, paths, repro, workflow), `tools/` (one module per command), `main.py` (lazy registry)
- `tests/`: pytest; hooks are loaded via `conftest.load_hook`
- `trash/`: gitignored old material; ignore it

## Data
No project data. Test fixtures are generated in `tmp_path`.

## Tools
- `gdr map [PATH]` before opening unfamiliar code; `gdr peek PATH` before reading or parsing a data file, notebook or log.
- Before writing a helper or verification script, run `gdr scripts`; reuse or extend. Save reusable ones in `scripts/` with a one-line module docstring.
- Scripts that produce results run through `gdr.run_cli` so each run gets a manifest; compare runs with `gdr runs` and `gdr diff`.
- Session state: a handoff in context comes from `.claude/handoff/`; get more with `gdr handoff show --section NAME` and
  `gdr handoff working-set` instead of re-exploring. Save state with `/handoff` before `/clear`.
- Papers: `gdr lib search` / `toc` / `read --section`; never read a whole paper; delegate full reads to `paper-reader`.

## Do not
- Edit `claude/hooks/gdr_handoff.py` directly: it is a verbatim copy of `src/gdr/tools/handoff.py`. Edit the module, then
  `cp src/gdr/tools/handoff.py claude/hooks/gdr_handoff.py` (a test enforces this).
- Add non-stdlib imports to `claude/hooks/*` or `src/gdr/tools/handoff.py`: hooks run under a bare `python` without gdr.
- Touch `trash/`.
