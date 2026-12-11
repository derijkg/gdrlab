from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from conftest import REPO

FINDER = REPO / 'claude' / 'lib' / 'gdr-py'
LAUNCHER = REPO / 'claude' / 'bin' / 'gdr'


def _build_module():  # a script module loaded by path
    spec = importlib.util.spec_from_file_location('build_plugin', REPO / 'scripts' / 'build_plugin.py')
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bundle_matches_sources() -> None:
    assert _build_module().differences() == [], 'run: python scripts/build_plugin.py'


def test_bundle_builds_and_runs_without_the_package(tmp_path: Path) -> None:
    lib = tmp_path / 'lib'
    _build_module().build(lib / 'gdr')
    (lib / 'gdr_main.py').write_text((REPO / 'claude' / 'lib' / 'gdr_main.py').read_text(encoding='utf-8'), encoding='utf-8')
    proc = subprocess.run([sys.executable, '-I', str(lib / 'gdr_main.py'), '--help'], capture_output=True, text=True,
                          cwd=tmp_path, check=False)
    assert proc.returncode == 0, proc.stderr
    names = {line.split()[0] for line in proc.stdout.splitlines() if line.startswith('  ')}
    assert names == {'fetch', 'peek', 'tokens', 'check', 'scripts', 'map', 'export', 'table', 'handoff', 'lib'}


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
