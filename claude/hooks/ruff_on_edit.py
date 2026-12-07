"""PostToolUse: run `ruff check` (no fixes) on an edited .py file and report issues to Claude.

Only real-error rules by default (E9 syntax, F pyflakes: undefined names, unused imports...),
so legacy style debt does not nag on every edit. Override with env GDR_RUFF_SELECT (e.g. "ALL" or "E,F,B").

Stdlib only. Looks for ruff on PATH, then in the active conda env ($CONDA_PREFIX),
then in the interpreter running this hook. Silent if ruff is not found or the file is clean.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

MAX_LINES = 20
DEFAULT_SELECT = 'E9,F'


def find_ruff() -> list[str] | None:
    exe = shutil.which('ruff')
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


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        file_path = (payload.get('tool_input') or {}).get('file_path', '')
        if not str(file_path).endswith(('.py', '.pyi')):
            return 0
        ruff = find_ruff()
        if ruff is None:
            return 0
        cwd = payload.get('cwd') or os.getcwd()
        proc = subprocess.run(
            [*ruff, 'check', '--output-format=concise', '--quiet', '--select', os.environ.get('GDR_RUFF_SELECT', DEFAULT_SELECT), str(file_path)],
            cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False, timeout=25,
        )
    except Exception as exc:  # noqa: BLE001 - fail open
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
