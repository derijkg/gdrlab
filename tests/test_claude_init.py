from __future__ import annotations

import json
from pathlib import Path

import pytest

from gdrlab.claude_init import _env_name, build_settings, scaffold_claude


def test_env_name_from_interpreter_path() -> None:
    assert _env_name(Path('C:/u/miniconda3/envs/nlp/python.exe')) == 'nlp'
    assert _env_name(Path('/home/u/miniconda3/envs/nlp/bin/python')) == 'nlp'


def test_settings_permissions_and_raw_data(tmp_path: Path) -> None:
    py = Path('C:/envs/x/python.exe')
    settings = build_settings(tmp_path, py, raw_data=False)
    allow = settings['permissions']['allow']
    assert 'Bash(sparing peek)' in allow and 'Bash(sparing peek *)' in allow and 'Bash(C:/envs/x/python.exe -m sparing check *)' in allow
    assert not any('replay' in rule or ' init' in rule for rule in allow)
    assert 'Bash(sparing handoff *)' in allow and 'Bash(sparing lib read *)' in allow
    assert 'Bash(gdrlab runs *)' in allow and 'Bash(sparing runs *)' not in allow
    assert not any('lib add' in rule for rule in allow)
    assert 'deny' not in settings['permissions']
    (tmp_path / 'data' / 'raw').mkdir(parents=True)
    assert build_settings(tmp_path, py, raw_data=False)['permissions']['deny'] == ['Edit(./data/raw/**)', 'Write(./data/raw/**)']
    assert settings['enabledPlugins'] == {'sparing@sparing': True}


def test_scaffold_is_idempotent_and_profiled(tmp_path: Path) -> None:
    (tmp_path / 'src').mkdir()
    first = dict(scaffold_claude(tmp_path, profile='lib', python=Path('C:/envs/proj/python.exe')))
    assert first['CLAUDE.md'] == 'created' and first['.claude/rules/tests.md'] == 'created'
    assert not (tmp_path / '.claude' / 'rules' / 'data.md').exists()
    assert not (tmp_path / '.claude' / 'agents').exists()
    text = (tmp_path / 'CLAUDE.md').read_text(encoding='utf-8')
    assert f'# {tmp_path.name}' in text and 'Conda env `proj`' in text and '- `src/`' in text and '$' not in text
    assert 'sparing plugin' in text and 'gdr ' not in text and 'handoff show' not in text  # skills cover the tools
    json.loads((tmp_path / '.claude' / 'settings.json').read_text(encoding='utf-8'))
    (tmp_path / 'CLAUDE.md').write_text('mine', encoding='utf-8')
    second = dict(scaffold_claude(tmp_path, profile='lib'))
    assert second['CLAUDE.md'].startswith('skipped') and '.gitignore' not in second
    assert (tmp_path / 'CLAUDE.md').read_text(encoding='utf-8') == 'mine'
    rules = (tmp_path / '.claude' / 'rules' / 'python.md').read_text(encoding='utf-8')
    assert rules.startswith('---\npaths:\n')
    data = dict(scaffold_claude(tmp_path, profile='data'))
    assert data['.claude/agents/stat-methodologist.md'] == 'created'
    with pytest.raises(ValueError):
        scaffold_claude(tmp_path, profile='nope')  # type: ignore[arg-type]
