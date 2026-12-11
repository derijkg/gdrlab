from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO, load_hook

FINDER = REPO / 'claude' / 'lib' / 'gdr-py'
LAUNCHER = REPO / 'claude' / 'bin' / 'gdr'


LIB = REPO / 'claude' / 'lib'


def test_plugin_runs_without_site_packages(tmp_path: Path) -> None:
    # -S: no site-packages, as for a user with a bare Python and nothing installed.
    proc = subprocess.run([sys.executable, '-I', '-S', str(LIB / 'gdr_main.py'), '--help'], capture_output=True, text=True,
                          cwd=tmp_path, check=False)
    assert proc.returncode == 0, proc.stderr
    names = {line.split()[0] for line in proc.stdout.splitlines() if line.startswith('  ')}
    assert names == {'fetch', 'peek', 'tokens', 'check', 'scripts', 'map', 'export', 'table', 'handoff', 'lib'}


def test_every_module_imports_with_the_stdlib_only() -> None:
    modules = sorted('.'.join(p.relative_to(LIB).with_suffix('').parts).removesuffix('.__init__')
                     for p in (LIB / 'gdr').rglob('*.py') if '__pycache__' not in p.parts)
    modules.remove('gdr.tools.tabular')  # needs pyarrow by design; peek --stats and `gdr table` import it lazily
    code = f'import sys; sys.path.insert(0, {str(LIB)!r})\n' + '\n'.join(f'import {m}' for m in modules)
    proc = subprocess.run([sys.executable, '-I', '-S', '-c', code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def _sh(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(['sh', *args], capture_output=True, text=True, env=env, check=False)


def test_finder_prefers_gdr_python_and_hook_mode_fails_open(tmp_path: Path) -> None:
    script = tmp_path / 'who.py'
    script.write_text('import sys; print(sys.version_info >= (3, 10))', encoding='utf-8')
    env = {**os.environ, 'GDR_PYTHON': sys.executable}
    proc = _sh([str(FINDER), str(script)], env)
    assert proc.returncode == 0 and proc.stdout.strip() == 'True', proc.stderr
    bare = {'PATH': str(tmp_path), 'SYSTEMROOT': os.environ.get('SYSTEMROOT', '')}
    sh = shutil.which('sh')
    assert sh is not None
    no_python = [sh, str(FINDER)]
    assert subprocess.run([*no_python, '--hook', str(script)], capture_output=True, text=True, env=bare, check=False).returncode == 0
    missing = subprocess.run([*no_python, str(script)], capture_output=True, text=True, env=bare, check=False)
    assert missing.returncode == 127 and 'GDR_PYTHON' in missing.stderr


def test_launcher_runs_bundled_gdr(tmp_path: Path) -> None:
    proc = subprocess.run(['sh', str(LAUNCHER), 'scripts'], capture_output=True, text=True, cwd=tmp_path,
                          env={**os.environ, 'GDR_PYTHON': sys.executable}, check=False)
    assert proc.returncode == 0, proc.stderr
    assert 'no scripts/ directory' in proc.stdout  # resolved to tmp_path, not to the plugin's own folder


def test_hooks_never_call_bare_python() -> None:
    hooks = json.loads((REPO / 'claude' / 'hooks' / 'hooks.json').read_text(encoding='utf-8'))['hooks']
    commands = [h['command'] for groups in hooks.values() for group in groups for h in group['hooks']]
    assert commands and all(c.startswith('sh "${CLAUDE_PLUGIN_ROOT}/lib/gdr-py" --hook ') for c in commands)


def _fake_python(path: Path, label: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\necho {label}\n', encoding='utf-8', newline='\n')
    path.chmod(0o755)
    return path


def test_finder_order_venv_conda_project(tmp_path: Path) -> None:
    venv = _fake_python(tmp_path / 'venv' / 'bin' / 'python', 'venv').parents[1]
    conda = _fake_python(tmp_path / 'conda' / 'bin' / 'python', 'conda').parents[1]
    project = _fake_python(tmp_path / 'project' / '.venv' / 'bin' / 'python', 'project').parents[2]
    cwd = _fake_python(tmp_path / 'cwd' / '.venv' / 'bin' / 'python', 'cwd').parents[2]
    own = _fake_python(tmp_path / 'own' / 'python', 'own')
    clean = {k: v for k, v in os.environ.items()
             if k not in ('GDR_PYTHON', 'VIRTUAL_ENV', 'CONDA_PREFIX', 'CONDA_DEFAULT_ENV', 'CLAUDE_PROJECT_DIR')}

    def pick(**env: str) -> str:
        proc = subprocess.run(['sh', str(FINDER), 'x.py'], capture_output=True, text=True, cwd=cwd,
                              env={**clean, **env}, check=False)
        return proc.stdout.strip() or proc.stderr

    every = {'VIRTUAL_ENV': str(venv), 'CONDA_PREFIX': str(conda), 'CONDA_DEFAULT_ENV': 'work', 'CLAUDE_PROJECT_DIR': str(project)}
    assert pick(GDR_PYTHON=str(own), **every) == 'own'
    assert pick(**every) == 'venv'
    assert pick(**{**every, 'VIRTUAL_ENV': ''}) == 'conda'
    assert pick(**{**every, 'VIRTUAL_ENV': '', 'CONDA_DEFAULT_ENV': 'base'}) == 'project'  # conda base is skipped
    assert pick() == 'cwd'


def test_entry_scripts_refuse_old_python(monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy
    monkeypatch.setattr(sys, 'version_info', (3, 9, 0))
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(REPO / 'claude' / 'lib' / 'gdr_main.py'), run_name='__main__')
    assert 'needs Python 3.10+' in str(exc.value.code) and 'GDR_PYTHON' in str(exc.value.code)
    for name in ('guard', 'ruff_on_edit'):
        assert load_hook(name).main() == 0  # returns before reading stdin
