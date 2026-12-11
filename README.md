# gdr

A personal coding toolbench in two halves:

- **`gdr` Python package**: run provenance (`RunSession`, `run_cli`), a signature-driven CLI builder
  (`auto_cli`), config loading, and token-cheap commands for working with an AI coding agent.
- **Claude Code plugin** (`claude/`): hooks, a skill and an agent that make Claude use those commands.

## Install

In each project's conda env:

```bash
python -m pip install -e "path/to/gdr[tabular]"    # [dev] for working on gdr itself
```

The plugin is installed once per machine, from inside Claude Code:

```
/plugin marketplace add path/to/gdr
/plugin install gdr@gdr        # choose "project" scope to enable it per project
```

## Commands

`gdr --help` lists them all, one line each.

| Command | What it does |
|---|---|
| `gdr peek PATH` | Capped preview of csv/parquet/jsonl/json/npy/ipynb/logs/dirs; `--stats` for a column profile |
| `gdr check` | ruff + pyright + pytest in this env, in parallel; prints failures only |
| `gdr map [PATH]` | Code outline: symbols with line numbers, one-line docs, imports / used-by |
| `gdr scripts` | The project's `scripts/` and gdr commands, one line each |
| `gdr export --compact` | Full signature and import/impact graph, written to a file |
| `gdr runs` / `inspect` / `diff` / `logs` / `replay` | Browse, compare and re-run recorded runs in `outputs/` |
| `gdr table profile\|sanitize\|cast\|dedup` | Tabular cleaning (needs `[tabular]`) |
| `gdr audit ...` | Rule-based data audits with quarantine and drift checks |
| `gdr handoff show\|write\|working-set\|status-line` | Save session state before `/clear` and restore it after; steer compaction (see below) |
| `gdr lib add\|search\|toc\|read\|note\|list\|doctor` | Paper library: arXiv/PDF to markdown with an outline, full-text search, bounded section reads, validated notes |
| `gdr init [--claude]` / `doctor` | Scaffold a workspace and/or Claude Code project files / show root, git and env info |

`gdr-table`, `gdr-audit` and `gdr-export` still work but are deprecated; they will be removed in 0.3.

## Use it in a project

```bash
cd my-project
python -m gdr init --claude            # CLAUDE.md, .claude/settings.json, .claude/rules/ (profile: --profile minimal|lib|data)
```

This writes a short CLAUDE.md with TODOs for you to fill in. It also writes settings that allow the
read-only gdr commands and enable the plugin, plus rules that load only when Claude touches matching
files. Existing files are never overwritten unless you pass `--force`.

## Run provenance in 15 lines

```python
from dataclasses import dataclass
from gdr import RunSession, run_cli

@dataclass
class Cfg:
    seed: int = 42
    lr: float = 1e-3

def main(run: RunSession, cfg: Cfg) -> None:
    run.seed(cfg.seed)
    with run.step("train"):
        ...
        run.record_metrics("eval", {"acc": 0.91})
        run.register_artifact("model", run.path("model.pt"))

if __name__ == "__main__":
    run_cli(main)   # python train.py --cfg.lr 0.01  |  --from-config-cli cfg.toml
```

Every run writes `outputs/main/<run_id>/manifest.json`: git commit and dirty flag, the exact
command, resolved params, environment, steps, metrics and artifacts. Use `gdr diff A B` to compare
two runs and `gdr replay` to re-run one.

## Plugin

| Part | Effect |
|---|---|
| `hooks/guard.py` | Blocks Read/`cat` of binary data and of large csv/jsonl/json/log/ipynb files, and names the `gdr peek` command to use instead; full reads of a library `source.md` are redirected to `gdr lib toc`/`read`. A Read with an explicit line limit is allowed, and `GDR_GUARD=off` disables the guard. If the guard errors, it lets the action through. |
| `hooks/ruff_on_edit.py` | After each `.py` edit, reports real errors only (syntax, undefined names). Unused imports and variables are left to `gdr check`. `GDR_RUFF` sets the ruff executable (needed with conda when no env is active); `GDR_RUFF_SELECT` / `GDR_RUFF_IGNORE` change the rules. |
| `hooks/handoff_hook.py` | SessionStart: after `/clear`, loads the handoff core; on a fresh start or after compaction, prints a one-line pointer. PreCompact: tells the summarizer what to keep (Claude Code uses the hook's stdout as compaction instructions). Nothing is written: the transcript already stores the summary. |
| `skills/gdr-tools` | Tells Claude when to use each command |
| `skills/research-library` | Search notes, then read sections, then delegate whole papers to `paper-reader` |
| `agents/paper-reader` | Reads one paper in its own context, writes notes via `gdr lib note`, returns the TL;DR and the answer |
| `skills/handoff` | `/handoff`: Claude writes goal, next step, dead ends and decisions to `.claude/handoff/HANDOFF.md`; also how to resume |
| `agents/stat-methodologist` | Read-only audit of statistics and ML pipelines for leakage and silent failures |

The hooks use only the standard library and run with `python` on PATH. `claude/hooks/gdr_handoff.py` is a verbatim copy of
`src/gdr/tools/handoff.py` (a test enforces it): after editing the module, run `cp src/gdr/tools/handoff.py claude/hooks/gdr_handoff.py`.

### Handoff workflow

1. When the status line turns red (`ctx 75% -> /handoff`), run `/handoff`, then `/clear`.
2. The new session starts with the handoff core already in context. Claude pulls more with `gdr handoff show --section ...`
   and `gdr handoff working-set` instead of re-exploring.
3. If auto-compaction fires first, the PreCompact hook tells the summary to keep decisions, dead ends, the next step and
   code anchors; afterwards a one-line pointer names the handoff.

`.claude/handoff/` ignores itself in git. Status line, in `~/.claude/settings.json`:

```json
"statusLine": {"type": "command", "command": "C:/path/to/env/python.exe -m gdr handoff status-line"}
```

## Layout

```
src/gdr/core/    cli/ (types, binding, dispatch), config, paths, logger, repro, workflow
src/gdr/tools/   peek, check, map, scripts, handoff, export, runs, workspace, tabular, auditkit/, library/
src/gdr/main.py  lazy command registry
claude/          the plugin
tests/
```

## Develop

```bash
python -m pip install -e ".[dev]"
gdr check        # ruff + pyright + pytest
```
