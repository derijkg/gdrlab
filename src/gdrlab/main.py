"""`gdrlab` entry point: a lazy command registry, so each command imports only what it needs."""
from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Sequence
from typing import Any

from gdrlab.core.cli import auto_cli

# name -> ("module:function", one-line summary). Function commands are bound by auto_cli.
COMMANDS: dict[str, tuple[str, str]] = {
    'runs': ('gdrlab.runs:runs', 'List recorded runs under outputs/'),
    'inspect': ('gdrlab.runs:inspect', "Print a run's manifest"),
    'diff': ('gdrlab.runs:diff', 'Diff params, metrics and artifacts of two runs'),
    'logs': ('gdrlab.runs:logs', "Print a run's log"),
    'replay': ('gdrlab.runs:replay', "Print (or execute) a run's recorded command"),
    'init': ('gdrlab.workspace:init', 'Scaffold a workspace and/or Claude Code project files'),
    'doctor': ('gdrlab.workspace:doctor', 'Project root, git state and environment info'),
    'export': ('gdrlab.tools.export:export', 'Export codebase source or linkage graph to a file (terminal use; large)'),
}
# name -> ("module:main", summary). Group commands own their sub-commands: main(argv, prog).
GROUPS: dict[str, tuple[str, str]] = {
    'audit': ('gdrlab.auditkit.cli:main', 'Data audits: run, shadow, drift, triage, inspect-item'),
    'table': ('gdrlab.tools.tabular:main', 'Tabular data: profile, sanitize, cast, dedup'),
}


def _load(ref: str) -> Callable[..., Any]:
    module, attr = ref.split(':')
    return getattr(importlib.import_module(module), attr)


def _help() -> str:
    rows = [*COMMANDS.items(), *GROUPS.items()]
    width = max(len(name) for name, _ in rows)
    body = '\n'.join(f'  {name:<{width}}  {summary}' for name, (_, summary) in rows)
    return f'usage: gdrlab <command> [options]\n\ncommands:\n{body}\n\nRun `gdrlab <command> --help` for options.'


def main(argv: Sequence[str] | None = None) -> Any:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else None
    if cmd in GROUPS:
        return _load(GROUPS[cmd][0])(args[1:], prog=f'gdrlab {cmd}')
    if cmd in COMMANDS:
        return auto_cli([_load(COMMANDS[cmd][0])], prog='gdrlab', argv=args)
    if cmd in (None, '-h', '--help'):
        print(_help())
        return None
    print(f'gdrlab: unknown command {cmd!r}\n\n{_help()}', file=sys.stderr)
    raise SystemExit(2)


if __name__ == '__main__':
    main()
