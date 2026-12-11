# gdrlab

Run provenance, run comparison and data audits for research code. Built on [gdr](https://github.com/derijkg/gdr),
which supplies the CLI binding (`auto_cli`), config loading, project paths and the reproducibility helpers.
Split from the gdr repository on 2026-12-11; the history before that is the gdr history.

## Install

Install gdr first, from its repository: a bare `gdr` requirement would be looked up on PyPI.

```bash
python -m pip install -e path/to/gdr
python -m pip install -e "path/to/gdrlab[tabular]"    # [dev] for working on gdrlab itself
```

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
| `gdrlab init [--claude]` / `doctor` | Scaffold a workspace and/or Claude Code project files / show root, git and env info |

## Claude Code project files

```bash
cd my-project
gdrlab init --claude            # CLAUDE.md, .claude/settings.json, .claude/rules/ (profile: --profile minimal|lib|data)
```

This writes a short CLAUDE.md with TODOs for you to fill in. It also writes settings that allow the
read-only gdr commands and enable the plugin, plus rules that load only when Claude touches matching
files. Existing files are never overwritten unless you pass `--force`.

## License

MIT (see [LICENSE](LICENSE)).
