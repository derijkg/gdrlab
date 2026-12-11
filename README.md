# gdr

A Claude Code plugin that keeps tool output small, so a session spends fewer tokens on file dumps, whole docs
pages and test logs. Claude calls bounded commands instead of reading everything, and guard hooks catch the
expensive reads it would otherwise make. Stdlib only: the plugin needs Python 3.10+ and nothing else.

## Install

In Claude Code:

```
/plugin marketplace add <git URL or local path of this repo>
/plugin install gdr@gdr
```

`gdr` is then on Claude's Bash PATH. It needs Python 3.10+ and uses the first one it finds: `$GDR_PYTHON`, the
active venv, the active conda env (not `base`), the project's `.venv`, then `python3` / `python` on PATH, then
`py -3` (on Windows, Claude Code's Git Bash is required). `gdr check` runs ruff, pyright and pytest in that
interpreter's environment. If the right one isn't found, set `GDR_PYTHON` in the project's
`.claude/settings.local.json`:

```json
{"env": {"GDR_PYTHON": "/path/to/project/env/bin/python"}}
```

## What it saves, per call

Measured on fixed inputs with `scripts/measure_calls.py` (full table and method: [docs/measurements.md](docs/measurements.md)):

| Method | Without gdr | With gdr | Saved |
|---|---|---|---|
| Claude Code docs page by section (4 pages) | 35-39k chars, the whole page | about 3k: outline + one section | 90-93% |
| Data preview (2.5 MB csv, 2.8 MB jsonl) | 110k-236k chars: Read's first 2000 lines | under 500 chars | 99.6-99.8% |
| Code outline (a 4-module package) | 60k chars: every module read whole | 9.6k: `gdr map` + two 40-line reads | 84% |
| Check run (2 failing tests, 1 lint and 1 type error) | 2.4k chars of raw ruff + pytest + pyright | 1.2k: failures only | 51% |

These are per call. Whether a whole session gets cheaper depends on how Claude uses the tools, and is not claimed
until an end-to-end comparison is done. To see where your own sessions' tokens go, run `gdr tokens`.

## What is in the plugin

| Part | What it does | Evidence |
|---|---|---|
| `gdr map`, `gdr peek`, `gdr check`, `gdr fetch` | Bounded code outline, data preview, check run, docs pages by section | Measured per call (above) |
| Guard hook (PreToolUse) | Blocks Read/`cat` of binary data and of large csv/jsonl/json/log/ipynb files and names the `gdr peek` command; blocks WebFetch of docs sites whose pages come back whole (Claude Code and Anthropic docs) and names the `gdr fetch` command. Other sites are left alone: WebFetch returns a short summary for them | By construction; the WebFetch hosts are measured (whole pages of 44-48k chars, against 0.2-4.5k summaries from 25 fetches on other sites) |
| `gdr tokens` | A session's requests, input processed, cost by kind (prices fitted exactly to Claude Code's cost records), output with estimated thinking, history by source, largest tool results, a reset simulation | A measuring tool |
| Handoff | A status line with the context size, a one-line reminder at a threshold (200k by default), `/handoff` to save state before `/clear`, and the state loaded again after it | Estimated: clearing at 200-300k with a handoff was cheapest in a simulation on 3 sessions |
| `gdr scripts` | Lists the project's reusable scripts, so Claude extends one instead of writing another | No saving claimed |
| ruff hook (PostToolUse) | Reports syntax errors and undefined names right after a `.py` edit | No saving claimed |

### Options

In `/config` (they apply to all your projects):

| Option | Default | What it does |
|---|---|---|
| `handoff_mode` | `remind` | At the threshold: `remind` shows you a one-line reminder; `write` has Claude write the handoff at the next natural break and ask you to `/clear`; `off` does nothing |
| `handoff_threshold` | 200000 | Context size (tokens) at which the handoff is due, repeated every 100k beyond it |
| `guard` | `on` | `off` lets every Read, `cat` and WebFetch through |
| `fetch_hosts` | empty | More hosts, comma-separated, whose WebFetch the guard sends to `gdr fetch` |
| `ruff_path` | empty | Absolute path to ruff for the after-edit check, if it is not on PATH or in the active env |

`GDR_PYTHON` (above) is an environment variable instead, because the right Python differs per project and `/config`
options reach only the hooks.

### Status line

The status line is the line under the prompt in Claude Code's terminal interface. Claude Code runs a command you
choose after each message and shows what it prints; Claude itself doesn't see it. gdr's command prints the context
size and `-> /handoff` once the threshold is passed. Add it to `~/.claude/settings.json`:

```json
"statusLine": {"type": "command", "command": "sh -c 'd=$(ls -d ~/.claude/plugins/cache/gdr/gdr/*/ | sort -V | tail -1); exec sh \"$d\"bin/gdr handoff status-line'"}
```

The command picks the newest installed version of the plugin, so it keeps working after an update.

## Without Claude Code

The plugin's code is also a pip package, for using `gdr` in a terminal or developing it:

```bash
python -m pip install -e "path/to/gdr[tabular]"    # [dev] for working on gdr itself
```

Extras: `tabular` (pyarrow, for `gdr table` and `gdr peek --stats` on parquet), `config` (tomli on Python 3.10,
pyyaml), `pdf` (`gdr lib add file.pdf`). The `pdf` extra installs pymupdf4llm, which is AGPL-licensed; gdr itself
does not include it. The `gdr-research` plugin in the same marketplace adds a paper-library skill and two agents.

### Commands

`gdr --help` lists them all, one line each.

| Command | What it does |
|---|---|
| `gdr peek PATH` | Capped preview of csv/parquet/jsonl/json/npy/ipynb/logs/dirs; `--stats` for a column profile |
| `gdr check` | ruff + pyright + pytest in this env, in parallel; prints failures only |
| `gdr map [PATH]` | Code outline: symbols with line numbers, one-line docs, imports / used-by |
| `gdr scripts` | The project's `scripts/` and gdr commands, one line each |
| `gdr tokens [SESSION]` | Where a Claude Code session's tokens went; `--list` for recent sessions |
| `gdr fetch URL` | Save a web page in the library and print its outline; read it with `gdr lib read ID --section` |
| `gdr export --compact` | Full signature and import/impact graph, written to a file |
| `gdr table profile\|sanitize\|cast\|dedup` | Tabular cleaning (needs `[tabular]`) |
| `gdr handoff show\|write\|working-set\|status-line` | Save session state before `/clear` and restore it after; steer compaction |
| `gdr lib add\|search\|toc\|read\|note\|list\|doctor` | Paper library: arXiv/web/PDF to markdown with an outline, full-text search, bounded section reads, validated notes |

## Layout

```
claude/            the gdr plugin
  lib/gdr/         the source: core/ (cli, config, paths, repro), tools/ (one module per command), main.py
  lib/gdr-py       finds a Python 3.10+; bin/gdr and the hooks run through it
  hooks/ skills/   guard, ruff-after-edit and handoff hooks; the gdr-tools and handoff skills
research/          the gdr-research plugin
scripts/           measure_calls.py, session_anatomy.py, fit_prices.py, claude_inventory.py
docs/              measurements, checked facts about Claude Code's configuration
tests/
```

## Develop

```bash
python -m pip install -e ".[dev]"
gdr check                             # ruff + pyright + pytest
python scripts/measure_calls.py       # per-call measurements; --write updates docs/measurements.md
```

Everything under `claude/lib/gdr` imports only the standard library at module level (a test runs it without
site-packages); `tools/tabular.py` is the one exception and is imported lazily.

## License

MIT (see [LICENSE](LICENSE)).
