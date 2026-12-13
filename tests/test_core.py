from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from gdrlab.core.config import (
    ConfigError,
    InvalidConfigValueError,
    UnknownConfigKeysError,
    UnsupportedConfigFormatError,
    coerce_dataclass,
    load_config_file,
)
from gdrlab.core.paths import find_project_root


@dataclass
class Sub:
    path: Path = Path('.')
    xs: list[int] = field(default_factory=list)


@dataclass
class Top:
    a: int = 0
    sub: Sub = field(default_factory=Sub)


def test_coerce_dataclass_nested_and_paths() -> None:
    out = coerce_dataclass(Top, {'a': 2, 'sub': {'path': 'd/x', 'xs': [1, 2]}})
    assert out == Top(a=2, sub=Sub(path=Path('d/x'), xs=[1, 2]))


def test_coerce_dataclass_errors() -> None:
    with pytest.raises(UnknownConfigKeysError):
        coerce_dataclass(Top, {'nope': 1})
    with pytest.raises(InvalidConfigValueError):
        coerce_dataclass(Top, {'sub': 3})


def test_load_config_formats_sections_and_manifest(tmp_path: Path) -> None:
    (tmp_path / 'c.toml').write_text('[train]\nlr = 0.1\n', encoding='utf-8')
    (tmp_path / 'c.yaml').write_text('a: 1\n', encoding='utf-8')
    (tmp_path / 'm.json').write_text(json.dumps({'run_id': 'r', 'resolved_kwargs': {'k': 1}}), encoding='utf-8')
    (tmp_path / 'c.ini').write_text('', encoding='utf-8')
    assert load_config_file(tmp_path / 'c.toml', section='train') == {'lr': 0.1}
    assert load_config_file(tmp_path / 'c.yaml') == {'a': 1}
    assert load_config_file(tmp_path / 'm.json') == {'k': 1}
    with pytest.raises(UnsupportedConfigFormatError):
        load_config_file(tmp_path / 'c.ini')
    with pytest.raises(ConfigError):
        load_config_file(tmp_path / 'c.toml', section='missing')


def test_find_project_root_env_and_markers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / '.gdr').write_text('', encoding='utf-8')
    deep = tmp_path / 'a' / 'b'
    deep.mkdir(parents=True)
    monkeypatch.delenv('GDRLAB_ROOT', raising=False)
    monkeypatch.delenv('GDR_ROOT', raising=False)
    assert find_project_root(deep) == tmp_path.resolve()
    monkeypatch.setenv('GDR_ROOT', str(deep))  # fallback for projects set up for gdr
    assert find_project_root() == deep.resolve()
    monkeypatch.setenv('GDRLAB_ROOT', str(tmp_path / 'a'))
    assert find_project_root() == (tmp_path / 'a').resolve()
