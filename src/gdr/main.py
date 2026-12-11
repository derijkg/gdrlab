"""`gdr` entry point: a lazy command registry, so each command imports only what it needs."""
from __future__ import annotations

import importlib
import importlib.util
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from .core.cli import auto_cli

_PACKAGE = Path(__file__).resolve().parent

# name -> ("module:function", one-line summary). Function commands are bound by auto_cli.
COMMANDS: dict[str, tuple[str, str]] = {
    'fetch': ('gdr.tools.fetch:fetch', 'Save a web page in the paper library and print its outline (instead of WebFetch)'),
    'peek': ('gdr.tools.peek:peek', 'Bounded preview of a data file, notebook, log or directory'),
    'tokens': ('gdr.tools.tokens:tokens', "Where a Claude Code session's tokens went + reset simulation"),
    'check': ('gdr.tools.check:check', 'ruff + pyright + pytest in this env; failures only'),
    'scripts': ('gdr.tools.scripts:scripts', 'Reusable project scripts + gdr commands, one line each'),
    'map': ('gdr.tools.map:map', 'Codebase outline: symbols + line numbers, docs, imports, dependents'),
    'export': ('gdr.tools.export:export', 'Export codebase source / linkage graph for LLM context'),
    'runs': ('gdr.tools.runs:runs', 'List recorded runs under outputs/'),
    'inspect': ('gdr.tools.runs:inspect', "Print a run's manifest"),
    'diff': ('gdr.tools.runs:diff', 'Diff params, metrics and artifacts of two runs'),
    'logs': ('gdr.tools.runs:logs', "Print a run's log"),
    'replay': ('gdr.tools.runs:replay', "Print (or execute) a run's recorded command"),
    'init': ('gdr.tools.workspace:init', 'Scaffold a gdr workspace'),
    'doctor': ('gdr.tools.workspace:doctor', 'Project root, git state and environment info'),
}
# name -> ("module:main", summary). Group commands own their sub-commands: main(argv, prog).
GROUPS: dict[str, tuple[str, str]] = {
    'table': ('gdr.tools.tabular:main', 'Tabular data: profile, sanitize, cast, dedup'),
    'audit': ('gdr.tools.auditkit.cli:main', 'Data audits: run, shadow, drift, triage, inspect-item'),
    'handoff': ('gdr.tools.handoff:main', 'Session handoff: show, write, working-set, status-line'),
    'lib': ('gdr.tools.library.cli:main', 'Paper library: add, search, toc, read, note, list, doctor'),
}


def _load(ref: str) -> Callable[..., Any]:
    module, attr = ref.split(':')
    return getattr(importlib.import_module(module), attr)


def available() -> dict[str, tuple[str, str]]:
    """Commands and groups whose module is present: the plugin bundles only the token-saving subset."""
    return {name: entry for name, entry in [*COMMANDS.items(), *GROUPS.items()] if _present(entry[0].split(':')[0])}


def _present(module: str) -> bool:
    """True if ``module`` is part of this copy of gdr (an editable install elsewhere may resolve modules it lacks)."""
    try:
        spec = importlib.util.find_spec(module)
    except ModuleNotFoundError:  # a parent package is missing
        return False
    return spec is not None and spec.origin is not None and Path(spec.origin).resolve().is_relative_to(_PACKAGE)


def _help() -> str:
    rows = list(available().items())
    width = max(len(name) for name, _ in rows)
    body = '\n'.join(f'  {name:<{width}}  {summary}' for name, (_, summary) in rows)
    return f'usage: gdr <command> [options]\n\ncommands:\n{body}\n\nRun `gdr <command> --help` for options.'


def _utf8_streams() -> None:
    """Windows consoles default to a legacy code page; gdr prints §, math and non-ASCII titles."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None and (stream.encoding or '').lower() not in ('utf-8', 'utf8'):
            reconfigure(encoding='utf-8', errors='replace')


def main(argv: Sequence[str] | None = None) -> Any:
    _utf8_streams()
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else None
    if cmd in GROUPS:
        return _load(GROUPS[cmd][0])(args[1:], prog=f'gdr {cmd}')
    if cmd in COMMANDS:
        return auto_cli([_load(COMMANDS[cmd][0])], prog='gdr', argv=args)
    if cmd in (None, '-h', '--help'):
        print(_help())
        return None
    print(f'gdr: unknown command {cmd!r}\n\n{_help()}', file=sys.stderr)
    raise SystemExit(2)


if __name__ == '__main__':
    main()
