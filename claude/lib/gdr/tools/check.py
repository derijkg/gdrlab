"""Run ruff, pyright and pytest in the current interpreter's env and print only what matters."""
from __future__ import annotations

import importlib.util
import json
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal

Status = Literal['ok', 'fail', 'skip', 'error']
_RUFF_ISSUE = re.compile(r'^.+:\d+:\d+: ')


@dataclass
class ToolResult:
    name: str
    status: Status
    summary: str
    lines: list[str] = field(default_factory=list)


def _module_available(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False)


def _missing(tool: str) -> ToolResult:
    return ToolResult(tool, 'skip', f'not installed in {sys.prefix} (python -m pip install {tool})')


def _cap(lines: list[str], max_lines: int) -> list[str]:
    if len(lines) <= max_lines:
        return lines
    return lines[:max_lines] + [f'... {len(lines) - max_lines} more lines']


def _posix_path_prefix(line: str) -> str:
    path, sep, rest = line.partition(':')
    if len(path) == 1 and rest[:1] in ('\\', '/'):  # drive letter, e.g. C:\x.py:1:2: ...
        drive_rest, sep2, tail = rest.partition(':')
        return f'{path}:{drive_rest.replace(chr(92), "/")}{sep2}{tail}'
    return path.replace('\\', '/') + sep + rest


def parse_ruff(proc: subprocess.CompletedProcess[str], max_lines: int) -> ToolResult:
    issues = [_posix_path_prefix(ln) for ln in proc.stdout.splitlines() if _RUFF_ISSUE.match(ln)]
    if proc.returncode == 0:
        return ToolResult('ruff', 'ok', 'clean')
    if proc.returncode == 1 and issues:
        return ToolResult('ruff', 'fail', f'{len(issues)} issue(s)', _cap(issues, max_lines))
    return ToolResult('ruff', 'error', f'exit {proc.returncode}', _cap((proc.stderr or proc.stdout).splitlines(), max_lines))


def parse_pyright(proc: subprocess.CompletedProcess[str], cwd: Path, warnings: bool, max_lines: int) -> ToolResult:
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return ToolResult('pyright', 'error', f'exit {proc.returncode}, no JSON report', _cap((proc.stderr or proc.stdout).splitlines(), max_lines))
    wanted = {'error', 'warning'} if warnings else {'error'}
    lines: list[str] = []
    for diag in report.get('generalDiagnostics', []):
        if diag.get('severity') not in wanted:
            continue
        file = Path(diag.get('file', '?'))
        try:
            file = file.relative_to(cwd)
        except ValueError:
            pass
        start = diag.get('range', {}).get('start', {})
        message = str(diag.get('message', '')).splitlines()[0] if diag.get('message') else ''
        rule = f' [{diag["rule"]}]' if diag.get('rule') else ''
        lines.append(f'{file.as_posix()}:{start.get("line", 0) + 1}:{start.get("character", 0) + 1}: {diag["severity"]}: {message}{rule}')
    summary = report.get('summary', {})
    n_err = summary.get('errorCount', 0)
    n_warn = summary.get('warningCount', 0)
    text = f'{n_err} error(s)' + (f', {n_warn} warning(s)' if warnings else '')
    failed = n_err > 0 or (warnings and n_warn > 0)
    return ToolResult('pyright', 'fail' if failed else 'ok', text, _cap(lines, max_lines))


def parse_pytest(proc: subprocess.CompletedProcess[str], max_lines: int) -> ToolResult:
    out = proc.stdout.splitlines()
    tail = next((ln.strip('= ').strip() for ln in reversed(out) if ln.strip()), f'exit {proc.returncode}')
    if proc.returncode == 0:
        return ToolResult('pytest', 'ok', tail)
    if proc.returncode == 5:
        return ToolResult('pytest', 'skip', 'no tests collected')
    if proc.returncode not in (1, 2):
        return ToolResult('pytest', 'error', tail, _cap((proc.stderr.splitlines() or out)[-max_lines:], max_lines))
    start = next((i for i, ln in enumerate(out) if ln.startswith('=') and ('FAILURES' in ln or 'ERRORS' in ln)), 0)
    summ = next((i for i, ln in enumerate(out) if 'short test summary info' in ln), len(out))
    summary_block = out[summ:]
    budget = max(max_lines - len(summary_block), 10)
    detail = _cap(out[start:summ], budget)
    return ToolResult('pytest', 'fail', tail, detail + summary_block)


def run_checks(
    *,
    cwd: Path,
    paths: list[str],
    ruff: bool,
    pyright: bool,
    pytest: bool,
    fix: bool,
    warnings: bool,
    pytest_args: list[str],
    max_lines: int,
) -> list[ToolResult]:
    py = sys.executable
    jobs: dict[str, Callable[[], ToolResult]] = {}

    def _ruff() -> ToolResult:
        if not _module_available('ruff'):
            return _missing('ruff')
        cmd = [py, '-m', 'ruff', 'check', '--output-format=concise', *(['--fix'] if fix else []), *(paths or ['.'])]
        return parse_ruff(_run(cmd, cwd), max_lines)

    def _pyright() -> ToolResult:
        if not _module_available('pyright'):
            return _missing('pyright')
        cmd = [py, '-m', 'pyright', '--outputjson', '--pythonpath', py, *paths]
        return parse_pyright(_run(cmd, cwd), cwd, warnings, max_lines)

    def _pytest() -> ToolResult:
        if not _module_available('pytest'):
            return _missing('pytest')
        cmd = [py, '-m', 'pytest', '-q', '--tb=short', '--no-header', *pytest_args]
        return parse_pytest(_run(cmd, cwd), max_lines)

    if ruff:
        jobs['ruff'] = _ruff
    if pyright:
        jobs['pyright'] = _pyright
    if pytest:
        jobs['pytest'] = _pytest
    with ThreadPoolExecutor(max_workers=max(len(jobs), 1)) as pool:
        futures = [pool.submit(fn) for fn in jobs.values()]
        return [f.result() for f in futures]


def format_results(results: list[ToolResult]) -> str:
    lines: list[str] = []
    for r in results:
        lines.append(f'{r.name:<8} {r.status.upper():<5} {r.summary}')
        lines += [f'  {ln}' for ln in r.lines]
    return '\n'.join(lines)


def check(
    paths: Annotated[list[str] | None, 'Files/dirs for ruff and pyright (default: whole project)'] = None,
    ruff: Annotated[bool, 'Run ruff check'] = True,
    pyright: Annotated[bool, 'Run pyright'] = True,
    pytest: Annotated[bool, 'Run pytest'] = True,
    fix: Annotated[bool, 'Let ruff apply safe autofixes'] = False,
    warnings: Annotated[bool, 'Also report pyright warnings'] = False,
    pytest_args: Annotated[str | None, 'Extra pytest args as one quoted string, e.g. "tests/test_x.py -k name"'] = None,
    max_lines: Annotated[int, 'Max detail lines per tool'] = 40,
) -> None:
    """Lint, type-check and test in this interpreter's env; print failures only. Exit 1 on any failure."""
    results = run_checks(
        cwd=Path.cwd(),
        paths=list(paths or []),
        ruff=ruff,
        pyright=pyright,
        pytest=pytest,
        fix=fix,
        warnings=warnings,
        pytest_args=shlex.split(pytest_args, posix=True) if pytest_args else [],
        max_lines=max_lines,
    )
    print(format_results(results))
    if any(r.status in ('fail', 'error') for r in results):
        raise SystemExit(1)
