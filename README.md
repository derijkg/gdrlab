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
| `hooks/guard.py` | Blocks Read/`cat` of binary data and of large csv/jsonl/json/log/ipynb files, and names the `gdr peek` command to use instead. A Read with an explicit line limit is allowed, and `GDR_GUARD=off` disables the guard. If the guard errors, it lets the action through. |
| `hooks/ruff_on_edit.py` | After each `.py` edit, reports real errors only (syntax, undefined names, unused imports). `GDR_RUFF_SELECT` widens the rule set. |
| `skills/gdr-tools` | Tells Claude when to use each command |
| `agents/stat-methodologist` | Read-only audit of statistics and ML pipelines for leakage and silent failures |

The hooks use only the standard library and run with `python` on PATH.

## Layout

```
src/gdr/core/    cli/ (types, binding, dispatch), config, paths, logger, repro, workflow
src/gdr/tools/   peek, check, export, runs, workspace, tabular, auditkit/
src/gdr/main.py  lazy command registry
claude/          the plugin
tests/
```

## Develop

```bash
python -m pip install -e ".[dev]"
gdr check        # ruff + pyright + pytest
```
