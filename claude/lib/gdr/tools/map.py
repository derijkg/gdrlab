"""Compact codebase outline for orientation: symbols with line numbers, one-line docs, imports and dependents."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from ..core.paths import find_project_root
from .export import build_linkage_graph, get_all_valid_files, resolve_section_files_via_graph

DOC_WIDTH = 90


def _doc(text: str) -> str:
    if not text:
        return ''
    return '  # ' + (text if len(text) <= DOC_WIDTH else text[: DOC_WIDTH - 3] + '...')


def _visible(name: str, private: bool) -> bool:
    return private or not name.startswith('_') or (name.startswith('__') and name.endswith('__') and name == '__init__')


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _dep_line(label: str, deps: dict[Path, set[str]], root: Path, limit: int = 8) -> str | None:
    if not deps:
        return None
    items = []
    for path, syms in sorted(deps.items(), key=lambda kv: str(kv[0])):
        names = sorted(syms)
        sym = '' if names == ['*'] else f" [{', '.join(names[:6])}{', ...' if len(names) > 6 else ''}]"
        items.append(f'{_rel(path, root)}{sym}')
    more = f' (+{len(items) - limit} more)' if len(items) > limit else ''
    return f'  {label}: ' + '; '.join(items[:limit]) + more


def render_map(
    files: list[Path],
    root: Path,
    signatures: dict[Path, dict[str, Any]],
    forward: dict[Path, dict[Path, set[str]]],
    reverse: dict[Path, dict[Path, set[str]]],
    *,
    private: bool = False,
    deps: bool = True,
    docs: bool = True,
) -> str:
    out: list[str] = []
    hidden = 0
    for path in sorted(files):
        if path.suffix != '.py':
            continue
        sig = signatures.get(path, {})
        body: list[str] = []
        consts = [c for c in sig.get('constants', []) if _visible(c, private)]
        hidden += len(sig.get('constants', [])) - len(consts)
        if consts:
            body.append(f"  const: {', '.join(consts[:12])}{' ...' if len(consts) > 12 else ''}")
        entries: list[tuple[int, list[str]]] = []
        for cls in sig.get('classes', []):
            if not _visible(cls['name'], private):
                hidden += 1
                continue
            bases = f"({cls['bases']})" if cls['bases'] else ''
            block = [f"  L{cls['line']} class {cls['name']}{bases}{_doc(cls['doc']) if docs else ''}"]
            for m in cls['methods']:
                if not _visible(m['name'], private):
                    hidden += 1
                    continue
                block.append(f"    L{m['line']} {m['name']}({m['args']}){_doc(m['doc']) if docs else ''}")
            entries.append((cls['line'], block))
        for fn in sig.get('functions', []):
            if not _visible(fn['name'], private):
                hidden += 1
                continue
            entries.append((fn['line'], [f"  L{fn['line']} {fn['name']}({fn['args']}){_doc(fn['doc']) if docs else ''}"]))
        for _, block in sorted(entries, key=lambda e: e[0]):
            body += block
        if deps:
            for line in (_dep_line('imports', forward.get(path, {}), root), _dep_line('used by', reverse.get(path, {}), root)):
                if line:
                    body.append(line)
        if not body and path.name == '__init__.py':
            continue
        out.append(f"{_rel(path, root)}{_doc(sig.get('module_doc', '')) if docs else ''}")
        out += body
    if hidden and not private:
        out.append(f'({hidden} private symbols hidden; --private to show)')
    return '\n'.join(out)


def build_map(
    target: Path | None = None,
    *,
    symbol: str | None = None,
    root: Path | None = None,
    private: bool = False,
    deps: bool = True,
    docs: bool = True,
    include_tests: bool = False,
    max_chars: int = 12000,
) -> str:
    root_dir = Path(root).resolve() if root is not None else find_project_root()
    all_files = get_all_valid_files(root_dir, include_tests=include_tests)
    py_files = [f for f in all_files if f.suffix == '.py']
    signatures, forward, reverse = build_linkage_graph(root_dir, py_files)
    if symbol is not None:
        seeds = resolve_section_files_via_graph(symbol, root_dir, all_files, signatures, forward, reverse, expand=False)
        selected = sorted(f for f in seeds if f.suffix == '.py')
    elif target is not None:
        base = (target if target.is_absolute() else Path.cwd() / target).resolve()
        selected = [f for f in py_files if f == base or base in f.parents]
        if not selected:
            raise FileNotFoundError(f'No Python files under {base} (project root {root_dir})')
    else:
        selected = py_files
    text = render_map(selected, root_dir, signatures, forward, reverse, private=private, deps=deps, docs=docs)
    if len(text) > max_chars:
        cut = text.rfind('\n', 0, max_chars)
        text = text[: cut if cut > 0 else max_chars] + f'\n... [truncated at {max_chars} chars: narrow with a PATH, --symbol, --no-deps or --no-docs]'
    return text


def map(
    target: Annotated[Path | None, 'File or directory to outline (default: whole project)'] = None,
    /,
    symbol: Annotated[str | None, 'Outline only files whose path or symbols match (their imports/dependents are listed)'] = None,
    private: Annotated[bool, 'Include _private symbols'] = False,
    deps: Annotated[bool, 'Show imports / used-by per file'] = True,
    docs: Annotated[bool, 'Show first docstring lines'] = True,
    include_tests: Annotated[bool, 'Include tests/'] = False,
    max_chars: Annotated[int, 'Hard cap on printed characters'] = 12000,
    root: Annotated[Path | None, 'Override detected project root'] = None,
) -> None:
    """Outline the codebase: symbols with line numbers, one-line docs, imports and dependents."""
    print(build_map(target, symbol=symbol, root=root, private=private, deps=deps, docs=docs, include_tests=include_tests, max_chars=max_chars))
