"""Index of reusable scripts (project scripts/ + gdr commands), one line each. Reads source only; runs nothing."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

from ..core.paths import find_project_root
from .export import get_clean_function_args

CLI_MARKERS: tuple[str, ...] = ('run_cli', 'auto_cli', 'tyro', 'typer', 'click', 'fire', 'argparse')
SUMMARY_WIDTH = 100


@dataclass
class ScriptInfo:
    path: Path
    summary: str
    cli: str | None = None
    functions: list[str] = field(default_factory=list)


def _first_line(text: str | None) -> str:
    stripped = (text or '').strip()
    return stripped.splitlines()[0].strip() if stripped else ''


def _detect_cli(tree: ast.Module) -> str | None:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split('.')[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names |= {alias.name for alias in node.names} | {(node.module or '').split('.')[0]}
    return next((marker for marker in CLI_MARKERS if marker in names), None)


def describe_script(path: Path) -> ScriptInfo:
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    except (SyntaxError, ValueError, OSError) as exc:
        return ScriptInfo(path, f'(unreadable: {type(exc).__name__}: {exc})')
    funcs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith('_')]
    summary = _first_line(ast.get_docstring(tree)) or next(
        (_first_line(ast.get_docstring(f)) for f in funcs if ast.get_docstring(f)), ''
    )
    return ScriptInfo(
        path=path,
        summary=summary or '(no docstring)',
        cli=_detect_cli(tree),
        functions=[f'{f.name}({get_clean_function_args(f)})' for f in funcs],
    )


def index_scripts(root: Path, dirs: list[str]) -> dict[str, list[ScriptInfo]]:
    found: dict[str, list[ScriptInfo]] = {}
    for rel in dirs:
        base = root / rel
        if not base.is_dir():
            continue
        files = sorted(p for p in base.rglob('*.py') if p.name != '__init__.py' and '__pycache__' not in p.parts)
        found[rel] = [describe_script(p) for p in files]
    return found


def _matches(info: ScriptInfo, needle: str) -> bool:
    hay = ' '.join([info.path.as_posix(), info.summary, *info.functions]).lower()
    return needle.lower() in hay


def render_scripts(
    index: dict[str, list[ScriptInfo]],
    root: Path,
    *,
    grep: str | None = None,
    verbose: bool = False,
    gdr_commands: list[str] | None = None,
) -> str:
    lines: list[str] = []
    if not index:
        lines.append('no scripts/ directory: save reusable helpers there, each with a one-line module docstring')
    for rel, infos in index.items():
        shown = [i for i in infos if grep is None or _matches(i, grep)]
        lines.append(f'{rel}/ ({len(shown)}{f" of {len(infos)}" if grep else ""})')
        width = max((len(i.path.relative_to(root / rel).as_posix()) for i in shown), default=0)
        for info in shown:
            name = info.path.relative_to(root / rel).as_posix()
            summary = info.summary if len(info.summary) <= SUMMARY_WIDTH else info.summary[: SUMMARY_WIDTH - 3] + '...'
            cli = f'  [{info.cli}]' if info.cli else ''
            lines.append(f'  {name:<{width}}  {summary}{cli}')
            if verbose:
                lines += [f'      {sig}' for sig in info.functions]
    if gdr_commands:
        lines.append(f'gdr: {", ".join(gdr_commands)}  (gdr <cmd> --help)')
    return '\n'.join(lines)


def scripts(
    grep: Annotated[str | None, 'Only scripts whose path, docstring or function names contain this text'] = None,
    verbose: Annotated[bool, 'Also list public function signatures'] = False,
    dirs: Annotated[list[str] | None, 'Directories to index, relative to the project root'] = None,
    gdr: Annotated[bool, 'Also list gdr commands'] = True,
    root: Annotated[Path | None, 'Override detected project root'] = None,
) -> None:
    """List reusable project scripts and gdr commands, one line each. Check this before writing a helper."""
    from ..main import COMMANDS, GROUPS

    root_dir = Path(root).resolve() if root is not None else find_project_root()
    index = index_scripts(root_dir, list(dirs or ['scripts']))
    print(render_scripts(index, root_dir, grep=grep, verbose=verbose, gdr_commands=[*COMMANDS, *GROUPS] if gdr else None))
