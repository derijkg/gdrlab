from __future__ import annotations

import json
from pathlib import Path

import pytest

from gdr.tools.claude_init import _env_name, build_settings, scaffold_claude
from gdr.tools.map import build_map
from gdr.tools.scripts import describe_script, index_scripts, render_scripts


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    (tmp_path / '.gdr').write_text('', encoding='utf-8')
    pkg = tmp_path / 'src' / 'pkg'
    pkg.mkdir(parents=True)
    (pkg / '__init__.py').write_text('', encoding='utf-8')
    (pkg / 'core.py').write_text(
        '"""Core maths."""\nLIMIT = 3\n_SECRET = 1\n\n\ndef add(a, b=1):\n    """Add two numbers."""\n    return a + b\n\n\n'
        'def _helper():\n    return 0\n\n\nclass Box:\n    """A box."""\n\n    def size(self):\n        return 1\n',
        encoding='utf-8',
    )
    (pkg / 'app.py').write_text('from pkg.core import add\n\n\ndef run():\n    return add(1)\n', encoding='utf-8')
    scripts = tmp_path / 'scripts'
    scripts.mkdir()
    (scripts / 'clean.py').write_text('"""Normalize dates."""\nfrom gdr import run_cli\n\n\ndef main(path: str) -> None:\n    pass\n', encoding='utf-8')
    (scripts / 'bare.py').write_text('import argparse\n', encoding='utf-8')
    (scripts / 'broken.py').write_text('def (:\n', encoding='utf-8')
    return tmp_path


def test_map_outline_lines_docs_and_deps(proj: Path) -> None:
    out = build_map(root=proj)
    assert 'src/pkg/core.py  # Core maths.' in out
    assert 'L6 add(a, b=1)  # Add two numbers.' in out
    assert 'L15 class Box  # A box.' in out and 'L18 size()' in out
    assert '_helper' not in out and '_SECRET' not in out and 'private symbols hidden' in out
    assert 'used by: src/pkg/app.py [add]' in out
    assert '_helper' in build_map(root=proj, private=True)


def test_map_symbol_and_path_selection(proj: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    only_box = build_map(symbol='Box', root=proj)
    assert 'src/pkg/core.py' in only_box and 'src/pkg/app.py' not in only_box.splitlines()[0]
    monkeypatch.chdir(proj)
    assert build_map(Path('src/pkg/app.py'), root=proj).startswith('src/pkg/app.py')
    with pytest.raises(FileNotFoundError):
        build_map(Path('nope'), root=proj)


def test_map_truncates(proj: Path) -> None:
    assert build_map(root=proj, max_chars=40).endswith('--no-docs]')


def test_scripts_index(proj: Path) -> None:
    clean = describe_script(proj / 'scripts' / 'clean.py')
    assert clean.summary == 'Normalize dates.' and clean.cli == 'run_cli' and clean.functions == ['main(path)']
    assert describe_script(proj / 'scripts' / 'bare.py').cli == 'argparse'
    assert describe_script(proj / 'scripts' / 'broken.py').summary.startswith('(unreadable: SyntaxError')
    out = render_scripts(index_scripts(proj, ['scripts']), proj, grep='date', gdr_commands=['peek'])
    assert out.splitlines() == ['scripts/ (1 of 3)', '  clean.py  Normalize dates.  [run_cli]', 'gdr: peek  (gdr <cmd> --help)']


def test_scripts_missing_dir(tmp_path: Path) -> None:
    assert 'no scripts/ directory' in render_scripts(index_scripts(tmp_path, ['scripts']), tmp_path)


def test_env_name_from_interpreter_path() -> None:
    assert _env_name(Path('C:/u/miniconda3/envs/nlp/python.exe')) == 'nlp'
    assert _env_name(Path('/home/u/miniconda3/envs/nlp/bin/python')) == 'nlp'


def test_settings_permissions_and_raw_data(tmp_path: Path) -> None:
    py = Path('C:/envs/x/python.exe')
    settings = build_settings(tmp_path, py, raw_data=False)
    allow = settings['permissions']['allow']
    assert 'Bash(gdr peek)' in allow and 'Bash(gdr peek *)' in allow and 'Bash(C:/envs/x/python.exe -m gdr check *)' in allow
    assert not any('replay' in rule or ' init' in rule for rule in allow)
    assert 'Bash(gdr handoff *)' in allow and 'Bash(gdr lib read *)' in allow
    assert not any('lib add' in rule for rule in allow)
    assert 'deny' not in settings['permissions']
    (tmp_path / 'data' / 'raw').mkdir(parents=True)
    assert build_settings(tmp_path, py, raw_data=False)['permissions']['deny'] == ['Edit(./data/raw/**)', 'Write(./data/raw/**)']
    assert settings['enabledPlugins'] == {'gdr@gdr': True}


def test_scaffold_is_idempotent_and_profiled(tmp_path: Path) -> None:
    (tmp_path / 'src').mkdir()
    first = dict(scaffold_claude(tmp_path, profile='lib', python=Path('C:/envs/proj/python.exe')))
    assert first['CLAUDE.md'] == 'created' and first['.claude/rules/tests.md'] == 'created'
    assert not (tmp_path / '.claude' / 'rules' / 'data.md').exists()
    text = (tmp_path / 'CLAUDE.md').read_text(encoding='utf-8')
    assert f'# {tmp_path.name}' in text and 'Conda env `proj`' in text and '- `src/`' in text and '$' not in text
    assert 'gdr handoff show' in text
    json.loads((tmp_path / '.claude' / 'settings.json').read_text(encoding='utf-8'))
    (tmp_path / 'CLAUDE.md').write_text('mine', encoding='utf-8')
    second = dict(scaffold_claude(tmp_path, profile='lib'))
    assert second['CLAUDE.md'].startswith('skipped') and '.gitignore' not in second
    assert (tmp_path / 'CLAUDE.md').read_text(encoding='utf-8') == 'mine'
    rules = (tmp_path / '.claude' / 'rules' / 'python.md').read_text(encoding='utf-8')
    assert rules.startswith('---\npaths:\n')
    with pytest.raises(ValueError):
        scaffold_claude(tmp_path, profile='nope')  # type: ignore[arg-type]
