"""PostToolUse: run `ruff check` (no fixes) on an edited .py file and report issues to Claude.

Only real-error rules by default (E9 syntax, F pyflakes: undefined names...), so legacy style debt
does not nag on every edit. F401/F841 (unused import/variable) are ignored: they fire mid-way through
multi-step edits; `gdr check` still catches them. Override with env GDR_RUFF_SELECT (e.g. "ALL")
and GDR_RUFF_IGNORE (empty string = ignore nothing).

Stdlib only. Looks for ruff at the ruff_path option (/config; an absolute path), then on PATH (absolute entries only,
never the working directory), then in the active conda env ($CONDA_PREFIX), then in the
interpreter running this hook. Silent if ruff is not found or the file is clean.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

MAX_LINES = 20
DEFAULT_SELECT = 'E9,F'
DEFAULT_IGNORE = 'F401,F841'


RUFF_NAMES = ('ruff.exe',) if os.name == 'nt' else ('ruff',)


def _on_path(cwd: Path) -> str | None:
    """Find ruff on PATH using absolute entries only, never the working directory.

    shutil.which on Windows searches the current directory first, which would run a
    ruff.exe/.bat planted in an untrusted repo. Only .exe is accepted on Windows.
    """
    try:
        here = cwd.resolve()
    except OSError:
        return None
    for entry in os.environ.get('PATH', '').split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        try:
            folder = Path(entry).resolve()
        except OSError:
            continue
        if folder == here:
            continue
        for name in RUFF_NAMES:
            candidate = folder / name
            if candidate.is_file():
                return str(candidate)
    return None


def find_ruff(cwd: Path) -> list[str] | None:
    explicit = os.environ.get('CLAUDE_PLUGIN_OPTION_RUFF_PATH')
    if explicit:
        path = Path(explicit)
        if not path.is_absolute() or not path.is_file():
            print(f'gdr ruff hook: ruff_path {explicit!r} (in /config) is not an absolute path to a file; ignoring it', file=sys.stderr)
        else:
            return [str(path)]
    exe = _on_path(cwd)
    if exe:
        return [exe]
    prefix = os.environ.get('CONDA_PREFIX') or os.environ.get('VIRTUAL_ENV')
    if prefix:
        for rel in ('python.exe', 'python', 'bin/python', 'Scripts/python.exe'):
            py = Path(prefix) / rel
            if py.is_file():
                probe = subprocess.run([str(py), '-c', 'import ruff'], capture_output=True, check=False)
                if probe.returncode == 0:
                    return [str(py), '-m', 'ruff']
                break
    if importlib.util.find_spec('ruff') is not None:
        return [sys.executable, '-m', 'ruff']
    return None


def _ignore_args() -> list[str]:
    ignore = os.environ.get('GDR_RUFF_IGNORE', DEFAULT_IGNORE)
    return ['--ignore', ignore] if ignore else []


def main() -> int:
    if sys.version_info < (3, 10):  # noqa: UP036  (an older Python may run hooks)
        return 0
    try:
        payload = json.load(sys.stdin)
        file_path = (payload.get('tool_input') or {}).get('file_path', '')
        if not str(file_path).endswith(('.py', '.pyi')):
            return 0
        cwd = payload.get('cwd') or os.getcwd()
        ruff = find_ruff(Path(cwd))
        if ruff is None:
            return 0
        proc = subprocess.run(
            [*ruff, 'check', '--output-format=concise', '--quiet', '--select', os.environ.get('GDR_RUFF_SELECT', DEFAULT_SELECT),
             *_ignore_args(), str(file_path)],
            cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False, timeout=25,
        )
    except Exception as exc:
        print(f'gdr ruff hook skipped: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 0
    if proc.returncode == 1 and proc.stdout.strip():
        lines = proc.stdout.strip().splitlines()
        extra = f'\n... {len(lines) - MAX_LINES} more' if len(lines) > MAX_LINES else ''
        print('[gdr ruff] issues in the file you just edited:\n' + '\n'.join(lines[:MAX_LINES]) + extra, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
