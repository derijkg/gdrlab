from __future__ import annotations

import subprocess
import sys

import pytest

COMMANDS = ['init', 'runs', 'inspect', 'diff', 'logs', 'replay', 'doctor', 'export', 'peek', 'check', 'map', 'scripts']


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


@pytest.mark.parametrize('group', ['table', 'audit'])
def test_group_help(group: str) -> None:
    proc = _gdr(group, '--help')
    assert proc.returncode == 0, proc.stderr
    assert f'gdr {group}' in proc.stdout


def test_unknown_command_exits_2() -> None:
    proc = _gdr('nope')
    assert proc.returncode == 2 and 'unknown command' in proc.stderr


def test_commands_load_lazily() -> None:
    code = (
        'import sys\n'
        'from gdr.main import main\n'
        'try:\n    main(["peek", "--help"])\nexcept SystemExit:\n    pass\n'
        'heavy = [m for m in ("gdr.tools.export", "gdr.tools.tabular", "gdr.tools.auditkit", "pyarrow") if m in sys.modules]\n'
        'print("HEAVY", heavy)\n'
    )
    proc = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=False)
    assert 'HEAVY []' in proc.stdout, proc.stdout + proc.stderr
