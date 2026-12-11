---
name: gdr-tools
description: Use when orienting in unfamiliar code, before writing a helper script, when inspecting data files (csv, parquet, jsonl, json, npy, feather), notebooks or large logs, when verifying Python changes, or when reading Claude Code docs pages. Provides `gdr map` (code outline), `gdr scripts` (existing helpers), `gdr peek` (bounded previews), `gdr check` (ruff + pyright + pytest, failures only) and `gdr fetch` (docs by section).
---

# gdr tools

`gdr` is on the Bash PATH while this plugin is enabled (stdlib only, nothing to install). It runs with
`$GDR_PYTHON`, else the active venv, conda env (not base) or the project's `.venv`, else `python3`/`python`: `gdr check`
tests in that interpreter's env.

## gdr map [PATH] — outline before opening files

Per file: one-line module doc, classes/functions with `L<line>` numbers and one-line docs, `imports:` and
`used by:` (with symbol names). Private names hidden (`--private`). Capped at 12k chars.
- `gdr map src/pkg/` — one package; `gdr map --symbol load_data` — only files defining/matching it.
- Then Read with offset/limit at the line numbers instead of whole files.

## gdr scripts — reuse before writing

Lists `scripts/*.py` with their one-line docstring and CLI style (`[run_cli]`, `[argparse]`...), plus gdr commands.
`--grep date` filters, `--verbose` adds signatures. Run it before writing any helper or verification script;
extend an existing one if it fits. New reusable scripts get a one-line module docstring.

## gdr fetch URL — docs pages by section

For sites whose pages WebFetch returns whole (Claude Code and Anthropic docs: 40k+ chars each; the guard points
you here): `gdr fetch URL` saves the page and prints its outline, then `gdr lib read ID --section "<heading>"` or
`gdr lib search "<terms>"`. Other sites: WebFetch already returns a short summary, keep using it.

Prefer `map` / `map --symbol` over `export`: export writes the whole graph to a file, which costs more to read.

## gdr peek PATH — look before you load

Bounded output (default cap 8000 chars). Never loads a whole file unless `--stats`.

| Target | Shows |
|---|---|
| csv/tsv | row count, delimiter, header, first 5 rows |
| parquet | schema, per-column null counts (from metadata), first rows (reads one batch) |
| feather/arrow, npy/npz | schema or shapes/dtypes |
| jsonl | line count, first rows as a table |
| json | structural skeleton (keys, types, list lengths); `--n` sets depth |
| ipynb | cells with first 15 source lines, output types, errors; `--outputs` adds text output |
| text/log | first 30 lines with line numbers; `--tail` for the last lines |
| directory | entries with sizes, counts by extension |

Flags: `--n N` (rows/lines/depth), `--tail`, `--stats` (full-scan profile: type, suggested type,
nulls, sentinel values like "n/a"/"onbekend", distinct), `--max-cols`, `--max-chars`.

Prefer `gdr peek` over Read/cat for any data file, and before writing code that parses one.
Use `--stats` before writing cleaning/casting code.

## gdr check — verify in one call

Runs ruff, pyright and pytest in parallel with the current interpreter; prints one status line per
tool plus only the failing lines (`file:line:col: ...`). Exit 1 if anything fails.

- `gdr check` — whole project
- `gdr check --paths src/pkg/mod.py --no-pytest` — fast loop on one file
- `gdr check --no-pyright --pytest-args "tests/test_x.py -k name"` — focused tests
- `--fix` lets ruff apply safe fixes; `--warnings` includes pyright warnings.

Run it after a batch of edits instead of separate ruff/pyright/pytest calls. On failure, read the
root cause and change code before re-running.

## Hooks shipped with this plugin

- A guard blocks Read/cat of binary data files and of large csv/jsonl/json/log/ipynb files,
  and tells you which `gdr peek` command to use instead. Reading text with an explicit `limit` is allowed.
  It also blocks WebFetch of docs sites that return whole pages and gives the `gdr fetch` command.
- After every edit to a .py file, ruff checks it for real errors (syntax, undefined names). Unused
  imports/variables are left to `gdr check`, so add an import before its use freely. Issues come back to you:
  fix them before moving on.
- Session handoff: after /clear or compaction, the handoff core is loaded into context; on a fresh start, a
  one-line "[gdr] Handoff ..." pointer. See the `handoff` skill.

## gdr handoff: resume without re-exploring

- `gdr handoff show` prints the core (goal, next step, dead ends, pending) under live git facts; `--section decisions`
  (prefix match) or `--full` for more. Anchors `path.py::symbol` are resolved to current line numbers.
- `gdr handoff working-set` outlines only the Python files changed on this branch: use it instead of `gdr map`
  for the current task.
- `/handoff` (skill) writes the handoff via `gdr handoff write -`.
