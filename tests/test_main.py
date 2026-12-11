from __future__ import annotations

import subprocess
import sys

import pytest

from gdrlab.main import COMMANDS, GROUPS


def _gdrlab(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, '-m', 'gdrlab', *args], capture_output=True, text=True, check=False)


@pytest.mark.parametrize('cmd', [*COMMANDS, *GROUPS])
def test_help(cmd: str) -> None:
    proc = _gdrlab(cmd, '--help')
    assert proc.returncode == 0, proc.stderr


def test_top_level_help_and_unknown() -> None:
    proc = _gdrlab('--help')
    assert proc.returncode == 0 and all(name in proc.stdout for name in [*COMMANDS, *GROUPS])
    assert _gdrlab('nope').returncode == 2
