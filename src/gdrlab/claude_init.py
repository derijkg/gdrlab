"""Scaffold Claude Code project files: CLAUDE.md, .claude/settings.json, .claude/rules/. Never overwrites unless forced."""
from __future__ import annotations

import json
import sys
from importlib import resources
from pathlib import Path
from string import Template
from typing import Any, Literal

Profile = Literal['minimal', 'lib', 'data']
PROFILE_RULES: dict[str, tuple[str, ...]] = {
    'minimal': ('python.md',),
    'lib': ('python.md', 'tests.md'),
    'data': ('python.md', 'data.md', 'tests.md'),
}
# Allowed without a prompt. `handoff` writes only under .claude/handoff/ (self-gitignored); `lib note` only into the
# paper library. `lib add` (network) still asks.
READ_ONLY_GDR = (
    'peek', 'check', 'map', 'scripts', 'export', 'handoff',
    'lib search', 'lib toc', 'lib read', 'lib list', 'lib note', 'lib doctor',
)
READ_ONLY_GDRLAB = ('runs', 'inspect', 'diff', 'logs', 'doctor')
LAYOUT_SKIP = frozenset({'outputs', 'build', 'dist', 'node_modules', 'venv', 'env', '__pycache__'})
LAYOUT_LIMIT = 12


def _template(rel: str) -> str:
    node = resources.files('gdrlab.templates').joinpath('claude')
    for part in rel.split('/'):
        node = node.joinpath(part)
    return node.read_text(encoding='utf-8')


def _posix(path: Path | str) -> str:
    return str(path).replace('\\', '/')


def _env_name(python: Path) -> str:
    """Conda env name from the interpreter path: envs/<name>/python.exe (Windows) or envs/<name>/bin/python."""
    env_dir = python.parent.parent if python.parent.name.lower() in ('bin', 'scripts') else python.parent
    return env_dir.name


def _layout(root: Path) -> str:
    dirs = sorted(
        p.name for p in root.iterdir()
        if p.is_dir() and not p.name.startswith('.') and p.name not in LAYOUT_SKIP and not p.name.endswith('.egg-info')
    )
    if not dirs:
        return '<!-- TODO: main directories and what lives in them. -->'
    lines = [f'- `{d}/`: <!-- TODO -->' for d in dirs[:LAYOUT_LIMIT]]
    if len(dirs) > LAYOUT_LIMIT:
        lines.append(f'- ... {len(dirs) - LAYOUT_LIMIT} more')
    return '\n'.join(lines)


def _gdr_marketplace() -> Path | None:
    """Repo root holding .claude-plugin/marketplace.json, if gdr is an editable install of that repo."""
    import gdr  # the plugin's repo: <repo>/claude/lib/gdr/__init__.py

    for candidate in Path(gdr.__file__).resolve().parents[1:4]:
        if (candidate / '.claude-plugin' / 'marketplace.json').is_file():
            return candidate
    return None


def build_settings(root: Path, python: Path, *, raw_data: bool) -> dict[str, Any]:
    py = _posix(python)
    gdr_cmds = [f'{prefix} {cmd}' for prefix in ('gdr', f'{py} -m gdr') for cmd in READ_ONLY_GDR]
    gdr_cmds += [f'{prefix} {cmd}' for prefix in ('gdrlab', f'{py} -m gdrlab') for cmd in READ_ONLY_GDRLAB]
    allow = [rule for cmd in gdr_cmds for rule in (f'Bash({cmd})', f'Bash({cmd} *)')]  # bare and with args
    allow += [f'Bash({py} -m {tool} *)' for tool in ('pytest', 'ruff', 'pyright')]
    allow += [f'Bash(git {cmd} *)' for cmd in ('status', 'diff', 'log', 'show')]
    settings: dict[str, Any] = {
        '$schema': 'https://json.schemastore.org/claude-code-settings.json',
        'permissions': {
            'allow': allow,
            'ask': ['Bash(git push *)', f'Bash({py} -m pip install *)', 'Bash(pip install *)'],
        },
        'enabledPlugins': {'gdr@gdr': True},
    }
    if raw_data or (root / 'data' / 'raw').is_dir():
        settings['permissions']['deny'] = ['Edit(./data/raw/**)', 'Write(./data/raw/**)']
    marketplace = _gdr_marketplace()
    if marketplace is not None:
        settings['extraKnownMarketplaces'] = {'gdr': {'source': {'source': 'directory', 'path': _posix(marketplace)}}}
    return settings


def _write(path: Path, content: str, *, force: bool, results: list[tuple[str, str]], root: Path) -> None:
    rel = path.relative_to(root).as_posix()
    if path.exists() and not force:
        results.append((rel, 'skipped (exists; --force to overwrite)'))
        return
    existed = path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')
    results.append((rel, 'overwritten' if existed else 'created'))


def scaffold_claude(
    root: Path,
    *,
    profile: Profile = 'data',
    python: Path | None = None,
    raw_data: bool = False,
    force: bool = False,
) -> list[tuple[str, str]]:
    """Write Claude Code project files under `root`; returns (relative path, action) pairs."""
    if profile not in PROFILE_RULES:
        raise ValueError(f'Unknown profile {profile!r}; choose from {sorted(PROFILE_RULES)}')
    root = root.resolve()
    py = (python or Path(sys.executable)).resolve()
    results: list[tuple[str, str]] = []
    claude_md = Template(_template('CLAUDE.md.tmpl')).safe_substitute(  # .tmpl: a CLAUDE.md here would load as context
        project=root.name, env_name=_env_name(py), python=_posix(py), layout=_layout(root)
    )
    _write(root / 'CLAUDE.md', claude_md, force=force, results=results, root=root)
    settings = build_settings(root, py, raw_data=raw_data)
    _write(root / '.claude' / 'settings.json', json.dumps(settings, indent=2) + '\n', force=force, results=results, root=root)
    for rule in PROFILE_RULES[profile]:
        _write(root / '.claude' / 'rules' / rule, _template(f'rules/{rule}'), force=force, results=results, root=root)
    gitignore = root / '.gitignore'
    lines = gitignore.read_text(encoding='utf-8').splitlines() if gitignore.exists() else []
    if '.claude/settings.local.json' not in lines:
        with gitignore.open('a', encoding='utf-8') as fh:
            fh.write(('\n' if lines and lines[-1].strip() else '') + '.claude/settings.local.json\n')
        results.append(('.gitignore', 'added .claude/settings.local.json'))
    return results
