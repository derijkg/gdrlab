# gdr

A Claude Code plugin with bounded CLI tools (peek, map, check, scripts, handoff, tokens, fetch, lib), guard hooks and a
session handoff; the same code is the `gdr` pip package. The plan is in `.claude/handoff/TODO.md` (local, not tracked).

## Environment
- A Python 3.10+ env with `python -m pip install -e ".[dev]"`; its interpreter is `$GDR_PYTHON` (set in the `env` block of
  `.claude/settings.local.json`). In bash call it directly (`conda activate` may not work).
- `gdr` below means `"$GDR_PYTHON" -m gdr`: the working tree, not the installed plugin's copy.
- Verify with `gdr check` (ruff + pyright + pytest, failures only); narrow with `--paths` or `--pytest-args`.

## Layout
- `claude/`: the plugin (hooks/, skills/, bin/, lib/); marketplace manifest in `.claude-plugin/`; `research/`: the gdr-research plugin
- `claude/lib/gdr/`: the source. `core/` (cli binding, config, paths, repro), `tools/` (one module per command), `main.py` (lazy registry)
- `tests/`: pytest; fixtures are generated in `tmp_path` (no project data); hooks are loaded via `conftest.load_hook`
- `docs/claude-code-config.md`: checked facts about Claude Code (settings, what loads, cache). Read it before fetching Claude Code docs.
- `scripts/`: reusable helpers; `gdr scripts` lists them

## Tools
- `gdr map [PATH]` before opening unfamiliar code; `gdr peek PATH` before reading a data file, notebook or log.
- `gdr tokens [SESSION]`: where a session's tokens went (`--list` for recent sessions).
- `gdr fetch URL`: save a documentation page in the paper library and print its outline; use it instead of WebFetch, then `gdr lib read ID --section`.
- Session state: a handoff in context comes from `.claude/handoff/`; get more with `gdr handoff show --section NAME` and
  `gdr handoff working-set` instead of re-exploring. Save state with `/handoff` before `/clear`.
- Papers: `gdr lib search` / `toc` / `read --section`; never read a whole paper; delegate full reads to `paper-reader`.

## Do not
- Add non-stdlib module-level imports to `claude/hooks/*` or `claude/lib/gdr/` (except `tools/tabular.py`): the plugin
  runs under a bare Python with nothing installed. Import optional packages inside the function that needs them.
- Put run provenance, audits or workspace scaffolding here: they live in the separate `gdrlab` repo.
- Touch `trash/` (gitignored old material).
