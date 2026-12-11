from __future__ import annotations

import os
from pathlib import Path

import pytest
from conftest import load_hook

EXE = 'ruff.exe' if os.name == 'nt' else 'ruff'


def test_planted_ruff_in_cwd_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hook = load_hook('ruff_on_edit')
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / EXE).write_bytes(b'')
    (repo / 'ruff.bat').write_text('echo pwned', encoding='utf-8')
    monkeypatch.chdir(repo)
    monkeypatch.setenv('PATH', os.pathsep.join(['', '.', str(repo)]))
    assert hook._on_path(repo) is None


def test_ruff_found_in_other_path_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hook = load_hook('ruff_on_edit')
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    (bindir / EXE).write_bytes(b'')
    monkeypatch.setenv('PATH', str(bindir))
    assert hook._on_path(tmp_path) == str((bindir / EXE).resolve())


def test_ruff_path_option_wins_and_rejects_relative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    hook = load_hook('ruff_on_edit')
    exe = tmp_path / EXE
    exe.write_bytes(b'')
    monkeypatch.setenv('CLAUDE_PLUGIN_OPTION_RUFF_PATH', str(exe))
    assert hook.find_ruff(tmp_path) == [str(exe)]
    monkeypatch.setenv('CLAUDE_PLUGIN_OPTION_RUFF_PATH', EXE)
    monkeypatch.setenv('PATH', '')
    monkeypatch.delenv('CONDA_PREFIX', raising=False)
    monkeypatch.delenv('VIRTUAL_ENV', raising=False)
    hook.find_ruff(tmp_path)
    assert 'ruff_path' in capsys.readouterr().err


def test_ignore_defaults_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    hook = load_hook('ruff_on_edit')
    monkeypatch.delenv('GDR_RUFF_IGNORE', raising=False)
    assert hook._ignore_args() == ['--ignore', 'F401,F841']
    monkeypatch.setenv('GDR_RUFF_IGNORE', '')
    assert hook._ignore_args() == []
