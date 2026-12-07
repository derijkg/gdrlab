from __future__ import annotations

import subprocess
import sys

import pytest

COMMANDS = ['init', 'runs', 'inspect', 'diff', 'logs', 'replay', 'doctor', 'export', 'peek', 'check']


def _gdr(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, '-m', 'gdr', *args], capture_output=True, text=True, check=False)


@pytest.mark.parametrize('cmd', COMMANDS)
def test_subcommand_help(cmd: str) -> None:
    proc = _gdr(cmd, '--help')
    assert proc.returncode == 0, proc.stderr
    assert 'usage:' in proc.stdout


def test_top_level_help_lists_commands() -> None:
    proc = _gdr('--help')
    assert proc.returncode == 0
    for cmd in COMMANDS:
        assert cmd in proc.stdout
