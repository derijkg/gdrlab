"""Workspace scaffolding and environment diagnostics."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal

from gdrlab.core.paths import find_project_root
from gdrlab.core.repro import collect_environment, git_metadata

_STARTER_EXAMPLE = '''from __future__ import annotations
import logging
from dataclasses import dataclass
from gdrlab import RunSession, run_cli

log = logging.getLogger(__name__)


@dataclass
class ExampleConfig:
    seed: int = 42
    message: str = "hello from gdrlab"
    steps: int = 3


def main(run: RunSession, cfg: ExampleConfig) -> None:
    run.seed(cfg.seed)
    log.info("Running in %s", run.out_dir)
    with run.step("work"):
        for i in range(1, cfg.steps + 1):
            log.info("step %d/%d: %s", i, cfg.steps, cfg.message)
        out_file = run.path("result.txt")
        out_file.write_text(cfg.message + "\\n", encoding="utf-8")
        run.register_artifact("result", out_file)
        run.record_metrics("summary", {"steps": cfg.steps})


if __name__ == "__main__":
    run_cli(main)
'''


_STARTER_TOML = '''seed = 42
message = "hello from config"
steps = 5
'''


def init(
    path: Annotated[Path, 'Target directory for the workspace'] = Path('.'),
    /,
    name: Annotated[str | None, 'Python package name under src/'] = None,
    force: Annotated[bool, 'Overwrite existing starter / Claude files'] = False,
    claude: Annotated[bool, 'Write Claude Code files: CLAUDE.md, .claude/settings.json, .claude/rules/'] = False,
    workspace: Annotated[bool | None, 'Create workspace dirs and examples (default: on, off when --claude is given)'] = None,
    profile: Annotated[Literal['minimal', 'lib', 'data'], 'Rules set for --claude: minimal=python, lib=+tests, data=+data/notebooks'] = 'data',
    raw_data: Annotated[bool, 'Deny edits to data/raw/ even if it does not exist yet'] = False,
) -> None:
    """Scaffold a gdrlab workspace and/or Claude Code project files. Existing files are kept unless --force."""
    root = path.resolve()
    if workspace if workspace is not None else not claude:
        _init_workspace(root, name=name, force=force)
    if claude:
        from .claude_init import scaffold_claude

        for rel, action in scaffold_claude(root, profile=profile, raw_data=raw_data, force=force):
            print(f'  {rel}: {action}')
        print('Next: fill the TODOs in CLAUDE.md; in Claude Code run `/plugin install sparing@sparing` if the plugin is not installed yet.')


def _init_workspace(root: Path, *, name: str | None, force: bool) -> None:
    root.mkdir(parents=True, exist_ok=True)
    pkg_name = (name or root.name).replace('-', '_').lower()
    for rel in ('configs', 'data', 'scripts', f'src/{pkg_name}', 'tests', 'outputs'):
        (root / rel).mkdir(parents=True, exist_ok=True)
    marker = root / '.gdr'
    if not marker.exists() or force:
        marker.write_text(f'project = "{pkg_name}"\n', encoding='utf-8')
    pkg_init = root / 'src' / pkg_name / '__init__.py'
    if not pkg_init.exists():
        pkg_init.write_text('from __future__ import annotations\n', encoding='utf-8')
    example_py = root / 'scripts' / 'example.py'
    if not example_py.exists() or force:
        example_py.write_text(_STARTER_EXAMPLE, encoding='utf-8')
    example_toml = root / 'configs' / 'example.toml'
    if not example_toml.exists() or force:
        example_toml.write_text(_STARTER_TOML, encoding='utf-8')
    gitignore = root / '.gitignore'
    existing_lines = gitignore.read_text(encoding='utf-8').splitlines() if gitignore.exists() else []
    needed = ['outputs/', '.venv/', '__pycache__/', '*.pyc']
    to_add = [line for line in needed if line not in existing_lines]
    if to_add:
        with gitignore.open('a', encoding='utf-8') as fh:
            if existing_lines and existing_lines[-1].strip():
                fh.write('\n')
            fh.write('\n'.join(to_add) + '\n')
    print(f'Initialized gdrlab workspace in {root}')
    print('Try: python scripts/example.py --from-config-cli configs/example.toml')


def doctor() -> None:
    root = find_project_root()
    sha, dirty = git_metadata(cwd=root)
    info = {
        'project_root': str(root),
        'outputs_dir': str(root / 'outputs'),
        'git_commit': sha,
        'git_dirty': dirty,
        'environment': collect_environment(probe_gpu=True),
    }
    print(json.dumps(info, indent=2, ensure_ascii=False))
