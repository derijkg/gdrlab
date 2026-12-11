# gdr

Toolbench for token-efficient Claude Code work: the `gdr` Python package (bounded CLI tools: peek, map, check, scripts,
handoff, tokens, lib; run provenance) and the Claude Code plugin in `claude/`. Being prepared for other users: the plan and
agreed direction are in `.claude/handoff/TODO.md`.

## Environment
- Conda env `gdr`. In bash call `C:/Users/User/miniconda3/envs/gdr/python.exe` directly (`conda activate` may not work).
- `gdr` below means `C:/Users/User/miniconda3/envs/gdr/python.exe -m gdr`.
- Verify with `gdr check` (ruff + pyright + pytest, failures only); narrow with `--paths` or `--pytest-args`.

## Layout
- `claude/`: the plugin (hooks/, skills/, agents/); marketplace manifest in `.claude-plugin/`
- `src/gdr/`: `core/` (cli binding, config, paths, repro, workflow), `tools/` (one module per command), `main.py` (lazy registry)
- `tests/`: pytest; fixtures are generated in `tmp_path` (no project data); hooks are loaded via `conftest.load_hook`
- `docs/claude-code-config.md`: checked facts about Claude Code (settings, what loads, cache). Read it before fetching Claude Code docs.
- `scripts/`: reusable helpers; `gdr scripts` lists them

## Tools
- `gdr map [PATH]` before opening unfamiliar code; `gdr peek PATH` before reading a data file, notebook or log.
- `gdr tokens [SESSION]`: where a session's tokens went (`--list` for recent sessions).
- `gdr fetch URL`: save a documentation page in the paper library and print its outline; use it instead of WebFetch, then `gdr lib read ID --section`.
- Results-producing scripts run through `gdr.run_cli` (one manifest per run); compare runs with `gdr runs` and `gdr diff`.
- Session state: a handoff in context comes from `.claude/handoff/`; get more with `gdr handoff show --section NAME` and
  `gdr handoff working-set` instead of re-exploring. Save state with `/handoff` before `/clear`.
- Papers: `gdr lib search` / `toc` / `read --section`; never read a whole paper; delegate full reads to `paper-reader`.

## Do not
- Edit `claude/hooks/gdr_handoff.py` directly: it is a verbatim copy of `src/gdr/tools/handoff.py`. Edit the module, then
  `cp src/gdr/tools/handoff.py claude/hooks/gdr_handoff.py` (a test enforces this).
- Add non-stdlib imports to `claude/hooks/*` or `src/gdr/tools/handoff.py`: hooks run under a bare `python` without gdr.
- Touch `trash/` (gitignored old material).
