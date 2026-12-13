# gdrlab

Run provenance, run comparison, data audits and tabular cleaning for research code. Standalone: it has its own CLI
binding (`auto_cli`), config loading, project paths and reproducibility helpers, and does not need
[sparing](https://github.com/derijkg/sparing) (the Claude Code plugin). `gdrlab init --claude` writes settings for using both.
Split from the gdr repository (now sparing) on 2026-12-11; the history before that is the gdr history.

## Install

```bash
python -m pip install -e "path/to/gdrlab[tabular]"    # [dev] for working on gdrlab itself
```

`examples/demo_pipeline.py` shows `run_cli` with sub-commands, nested dataclass configs and `latest_artifact`:
`python examples/demo_pipeline.py prepare`, then `train --from-config-cli examples/demo_train.toml`, then `evaluate`.

## Run provenance in 15 lines

```python
from dataclasses import dataclass
from gdrlab import RunSession, run_cli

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
command, resolved params, environment, steps, metrics and artifacts. Use `gdrlab diff A B` to compare
two runs and `gdrlab replay` to re-run one.

## Commands

| Command | What it does |
|---|---|
| `gdrlab runs` / `inspect` / `diff` / `logs` / `replay` | Browse, compare and re-run recorded runs in `outputs/` |
| `gdrlab audit ...` | Rule-based data audits with quarantine and drift checks |
| `gdrlab table profile\|sanitize\|cast\|dedup` | Tabular profiling and cleaning (needs `[tabular]`) |
| `gdrlab export` | The codebase or its signature/import graph written to one file, e.g. for a chat model (large) |
| `gdrlab init [--claude]` / `doctor` | Scaffold a workspace and/or Claude Code project files / show root, git and env info |

## Claude Code project files

```bash
cd my-project
gdrlab init --claude            # CLAUDE.md, .claude/settings.json, .claude/rules/ (+ .claude/agents/ for --profile data)
```

This writes a short CLAUDE.md with TODOs for you to fill in. It also writes settings that allow the
read-only sparing commands and enable the plugin, plus rules that load only when Claude touches matching
files, and for the `data` profile a `stat-methodologist` subagent that audits analysis code for leakage and
silent failures. Existing files are never overwritten unless you pass `--force`.

## License

MIT (see [LICENSE](LICENSE)).
