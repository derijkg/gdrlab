from __future__ import annotations

import json
import subprocess
from pathlib import Path

from gdr.tools.check import format_results, parse_pyright, parse_pytest, parse_ruff


def _proc(rc: int, out: str = '', err: str = '') -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=out, stderr=err)


def test_ruff_clean_and_issues() -> None:
    assert parse_ruff(_proc(0, 'All checks passed!\n'), 40).status == 'ok'
    res = parse_ruff(_proc(1, 'a.py:1:8: F401 `os` imported but unused\nFound 1 error.\n'), 40)
    assert res.status == 'fail' and res.lines == ['a.py:1:8: F401 `os` imported but unused']


def test_ruff_crash_is_error() -> None:
    assert parse_ruff(_proc(2, err='bad config'), 40).status == 'error'


def test_pyright_filters_errors_and_relativizes(tmp_path: Path) -> None:
    report = {
        'generalDiagnostics': [
            {'file': str(tmp_path / 'src' / 'm.py'), 'severity': 'error', 'message': 'Bad type\nmore', 'rule': 'reportArgumentType',
             'range': {'start': {'line': 9, 'character': 4}}},
            {'file': str(tmp_path / 'src' / 'm.py'), 'severity': 'warning', 'message': 'meh', 'range': {'start': {'line': 0, 'character': 0}}},
        ],
        'summary': {'errorCount': 1, 'warningCount': 1},
    }
    res = parse_pyright(_proc(1, json.dumps(report)), tmp_path, warnings=False, max_lines=40)
    assert res.status == 'fail'
    assert res.lines == ['src/m.py:10:5: error: Bad type [reportArgumentType]']


def test_pyright_non_json_is_error(tmp_path: Path) -> None:
    assert parse_pyright(_proc(1, 'boom'), tmp_path, warnings=False, max_lines=40).status == 'error'


def test_pytest_outcomes() -> None:
    assert parse_pytest(_proc(0, '..\n2 passed in 0.01s\n'), 40).summary == '2 passed in 0.01s'
    assert parse_pytest(_proc(5, 'no tests ran\n'), 40).status == 'skip'
    out = (
        '.F\n=================== FAILURES ===================\n___ test_x ___\ntests/t.py:3: in test_x\n'
        'E   assert 1 == 2\n=========== short test summary info ============\n'
        'FAILED tests/t.py::test_x - assert 1 == 2\n1 failed, 1 passed in 0.02s\n'
    )
    res = parse_pytest(_proc(1, out), 40)
    assert res.status == 'fail' and res.summary == '1 failed, 1 passed in 0.02s'
    assert 'E   assert 1 == 2' in res.lines and res.lines[-2].startswith('FAILED')


def test_pytest_long_failure_keeps_summary() -> None:
    body = ['= FAILURES =', *[f'noise {i}' for i in range(200)], '= short test summary info =', 'FAILED t::x', '1 failed']
    res = parse_pytest(_proc(1, '\n'.join(body)), 20)
    assert res.lines[-2:] == ['FAILED t::x', '1 failed']
    assert any(ln.startswith('... ') for ln in res.lines)


def test_format_results_layout() -> None:
    res = parse_ruff(_proc(1, 'a.py:1:1: E1 x\n'), 40)
    assert format_results([res]) == 'ruff     FAIL  1 issue(s)\n  a.py:1:1: E1 x'


def test_ruff_paths_normalized_to_posix() -> None:
    res = parse_ruff(_proc(1, r'src\pkg\a.py:1:8: F401 x' + '\n' + r'C:\abs\b.py:2:1: E1 y' + '\n'), 40)
    assert res.lines == ['src/pkg/a.py:1:8: F401 x', 'C:/abs/b.py:2:1: E1 y']
