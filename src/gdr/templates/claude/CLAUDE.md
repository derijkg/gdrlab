# $project

<!-- TODO: what this project does and for whom, in 1-3 lines. -->

## Environment
- Conda env `$env_name`. In bash call `$python` directly (`conda activate` may not work).
- `gdr` below means `$python -m gdr`.
- Verify with `gdr check` (ruff + pyright + pytest, failures only); narrow with `--paths` or `--pytest-args`.

## Layout
$layout

## Data
<!-- TODO: where data lives, what is raw and immutable, sensitivity (personal data?), size. -->

## Tools
- `gdr map [PATH]` before opening unfamiliar code; `gdr peek PATH` before reading or parsing a data file, notebook or log.
- Before writing a helper or verification script, run `gdr scripts`; reuse or extend. Save reusable ones in `scripts/` with a one-line module docstring.
- Scripts that produce results run through `gdr.run_cli` so each run gets a manifest; compare runs with `gdr runs` and `gdr diff`.
- Session state: a handoff in context comes from `.claude/handoff/`; get more with `gdr handoff show --section NAME` and
  `gdr handoff working-set` instead of re-exploring. Save state with `/handoff` before `/clear`.
- Papers: `gdr lib search` / `toc` / `read --section`; never read a whole paper; delegate full reads to `paper-reader`.

## Do not
<!-- TODO: files or directories Claude must not modify. -->
