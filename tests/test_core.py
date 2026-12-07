from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from gdr import (
    ConfigError,
    InvalidConfigValueError,
    RunSession,
    UnknownConfigKeysError,
    UnsupportedConfigFormatError,
    coerce_dataclass,
    current_run,
    find_project_root,
    latest_artifact,
    latest_run_dir,
    list_runs,
    load_config_file,
    load_manifest,
    run_cli,
)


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
    monkeypatch.delenv('GDR_ROOT', raising=False)
    assert find_project_root(deep) == tmp_path.resolve()
    monkeypatch.setenv('GDR_ROOT', str(deep))
    assert find_project_root() == deep.resolve()


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv('GDR_ROOT', str(tmp_path))
    return tmp_path


def test_run_session_manifest_steps_artifacts(project: Path) -> None:
    out: Path | None = None
    with RunSession('job', params={'p': 1}, skip_git=True, skip_env=True, console=False) as run:
        assert current_run() is run
        with run.step('work'):
            out = run.path('res.txt')
            out.write_text('ok', encoding='utf-8')
            run.register_artifact('res', out)
            run.record_metrics('m', {'acc': 0.9})
    manifest = load_manifest(run.out_dir)
    assert manifest['status'] == 'success' and manifest['resolved_kwargs'] == {'p': 1}
    assert manifest['steps'][0]['name'] == 'work' and manifest['steps'][0]['status'] == 'success'
    assert manifest['metrics'] == {'m': {'acc': 0.9}}
    assert list_runs('job') == [run.out_dir]
    assert latest_run_dir('job') == run.out_dir
    assert out is not None and latest_artifact('job', 'res') == out.resolve()
    assert (run.out_dir / 'job.log').is_file()


def test_run_session_records_error(project: Path) -> None:
    with pytest.raises(RuntimeError), RunSession('bad', skip_git=True, skip_env=True, console=False) as run:
        raise RuntimeError('kaput')
    manifest = load_manifest(run.out_dir)
    assert manifest['status'] == 'error' and 'kaput' in manifest['error']


def pipeline(run: RunSession, n: int = 2) -> int:
    run.record_metrics('out', {'n': n})
    return n * 2


def test_run_cli_creates_session_and_injects(project: Path) -> None:
    assert run_cli(pipeline, argv=['--n', '4']) == 8
    run_dir = latest_run_dir('pipeline')
    assert run_dir is not None
    manifest = load_manifest(run_dir)
    assert manifest['status'] == 'success' and manifest['metrics'] == {'out': {'n': 4}}
    assert manifest['resolved_kwargs'] == {'n': 4}
