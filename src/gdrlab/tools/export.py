"""Export codebase source or its signature/import graph (with blast radius) to a file, for LLM context."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Annotated, Any, Literal

from ..core.cli import auto_cli
from ..core.paths import find_project_root
from .codegraph import Deps, build_linkage_graph, expand_graph, get_all_valid_files, resolve_section_files_via_graph


class ExportError(ValueError):
    pass


def trace_entry_files(
    entry: Path,
    root_dir: Path,
    all_files: list[Path],
    forward_deps: Deps,
    reverse_deps: Deps,
    *,
    include_blast_radius: bool = False,
) -> set[Path]:
    candidate = entry if entry.is_absolute() else root_dir / entry
    resolved_entry = candidate.resolve()
    if not resolved_entry.is_file():
        raise FileNotFoundError(f'Entrypoint file not found: {resolved_entry}')
    resolved_map = {f.resolve(): f for f in all_files}
    canon_entry = resolved_map.get(resolved_entry)
    if canon_entry is None:
        raise ExportError(f'Entrypoint {resolved_entry} is outside valid project files.')
    return expand_graph({canon_entry}, forward_deps, reverse_deps, include_blast_radius=include_blast_radius)


def render_compact_markdown(
    files_to_export: list[Path],
    root_dir: Path,
    signatures: dict[Path, dict[str, Any]],
    forward_deps: Deps,
    reverse_deps: Deps,
    *,
    label: str | None = None,
) -> str:
    tag = f' ({label})' if label else ''
    lines = [
        f'# Codebase Linkage & Blast Radius Graph{tag}',
        '> Format: `[File]` -> **def** (symbols defined) | **imports** | **impacts** (files affected if this file changes)',
        '',
    ]
    for path in sorted(files_to_export):
        if path.suffix != '.py' or path.name == '__init__.py':
            continue
        rel_path = path.relative_to(root_dir).as_posix()
        sig = signatures.get(path, {})
        f_deps = forward_deps.get(path, {})
        r_deps = reverse_deps.get(path, {})
        consts = sig.get('constants', [])
        funcs = sig.get('functions', [])
        classes = sig.get('classes', [])
        if not (consts or funcs or classes or f_deps or r_deps):
            continue
        lines.append(f'### `{rel_path}`')
        if consts or funcs or classes:
            if funcs and not classes and not consts:
                fn_strs = [f"`{fn['name']}({fn['args']})`" for fn in funcs]
                lines.append(f"- **def**: {', '.join(fn_strs)}")
            else:
                lines.append('- **def**:')
                if consts:
                    lines.append(f"  - `const`: {', '.join(consts)}")
                if funcs:
                    fn_strs = [f"`{fn['name']}({fn['args']})`" for fn in funcs]
                    lines.append(f"  - `fn`: {', '.join(fn_strs)}")
                for cls in classes:
                    bases_str = f"({cls['bases']})" if cls['bases'] else ''
                    if cls['methods']:
                        method_strs = [f"{m['name']}({m['args']})" for m in cls['methods']]
                        lines.append(f"  - `class {cls['name']}{bases_str}`: {', '.join(method_strs)}")
                    else:
                        lines.append(f"  - `class {cls['name']}{bases_str}`")
        if f_deps:
            lines.append('- **imports**:')
            for target_path, syms in sorted(f_deps.items(), key=lambda x: str(x[0])):
                target_rel = target_path.relative_to(root_dir).as_posix()
                sym_list = sorted(syms)
                sym_str = '[*]' if sym_list == ['*'] else f"[{', '.join(sym_list)}]"
                lines.append(f'  - `{target_rel}`: `{sym_str}`')
        if r_deps:
            lines.append('- **impacts ->**')
            for dep_path, syms in sorted(r_deps.items(), key=lambda x: str(x[0])):
                dep_rel = dep_path.relative_to(root_dir).as_posix()
                sym_list = sorted(syms)
                sym_str = '[*]' if sym_list == ['*'] else f"[{', '.join(sym_list)}]"
                lines.append(f'  - `{dep_rel}`: `{sym_str}`')
        lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def render_compact_json(
    files_to_export: list[Path],
    root_dir: Path,
    signatures: dict[Path, dict[str, Any]],
    forward_deps: Deps,
    reverse_deps: Deps,
) -> str:
    modules_dict: dict[str, Any] = {}
    for path in sorted(files_to_export):
        if path.suffix != '.py' or path.name == '__init__.py':
            continue
        rel_path = path.relative_to(root_dir).as_posix()
        sig = signatures.get(path, {})
        f_deps = {k.relative_to(root_dir).as_posix(): sorted(v) for k, v in forward_deps.get(path, {}).items() if k.name != '__init__.py'}
        r_deps = {k.relative_to(root_dir).as_posix(): sorted(v) for k, v in reverse_deps.get(path, {}).items() if k.name != '__init__.py'}
        if not sig.get('constants') and not sig.get('functions') and not sig.get('classes') and not f_deps and not r_deps:
            continue
        modules_dict[rel_path] = {'def': sig, 'imports': f_deps, 'impacts': r_deps}
    return json.dumps({'modules': modules_dict}, indent=2)


class DocstringStripper(ast.NodeTransformer):
    def _strip_docstring(self, node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> Any:
        if (
            node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            node.body.pop(0)
            if not node.body:
                node.body.append(ast.Pass())
        return self.generic_visit(node)

    def visit_Module(self, node: ast.Module) -> Any:
        return self._strip_docstring(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> Any:
        return self._strip_docstring(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> Any:
        return self._strip_docstring(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> Any:
        return self._strip_docstring(node)


def compress_whitespace(code: str) -> str:
    lines = [line.rstrip() for line in code.splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    cleaned: list[str] = []
    empty_count = 0
    for line in lines:
        if not line:
            empty_count += 1
            if empty_count <= 1:
                cleaned.append(line)
        else:
            empty_count = 0
            cleaned.append(line)
    return '\n'.join(cleaned)


def clean_python_code(code: str, strip_comments: bool = True) -> str:
    if not strip_comments:
        return compress_whitespace(code)
    try:
        tree = ast.parse(code)
        transformed = DocstringStripper().visit(tree)
        ast.fix_missing_locations(transformed)
        return ast.unparse(transformed)
    except (SyntaxError, ValueError, RecursionError):
        return compress_whitespace(code)


def _read_cleaned(path: Path, *, strip_comments: bool) -> str:
    try:
        raw_code = path.read_text(encoding='utf-8')
        return clean_python_code(raw_code, strip_comments=strip_comments) if path.suffix == '.py' else compress_whitespace(raw_code)
    except (OSError, ValueError) as exc:
        return f'Error reading file: {exc}'


def build_filtered_tree(files: list[Path], root_dir: Path) -> str:
    tree_dict: dict[str, Any] = {}
    for f in sorted(files):
        rel = f.relative_to(root_dir)
        curr = tree_dict
        for part in rel.parts:
            curr = curr.setdefault(part, {})
    lines = ['.']

    def _render(d: dict[str, Any], prefix: str = '') -> None:
        keys = sorted(d.keys())
        for idx, key in enumerate(keys):
            is_last = idx == len(keys) - 1
            connector = '└── ' if is_last else '├── '
            lines.append(f'{prefix}{connector}{key}')
            if d[key]:
                sub_prefix = prefix + ('    ' if is_last else '│   ')
                _render(d[key], sub_prefix)

    _render(tree_dict)
    return '\n'.join(lines)


def export_codebase(
    *,
    section: str | None = None,
    dir: Path | None = None,
    entry: Path | None = None,
    compact: bool = False,
    full: bool = False,
    format: Literal['xml', 'markdown', 'json'] | None = None,
    output: Path | None = None,
    strip_comments: bool = True,
    tree: bool = True,
    blast_radius: bool = True,
    include_tests: bool = False,
    root: Path | None = None,
) -> tuple[Path, int]:
    root_dir = Path(root).resolve() if root is not None else find_project_root()
    if not root_dir.is_dir():
        raise NotADirectoryError(f'Project root does not exist: {root_dir}')
    if sum(x is not None for x in (entry, section, dir)) > 1:
        raise ExportError('Specify at most one of --entry, --section, or --dir.')

    all_valid_files = get_all_valid_files(root_dir, include_tests=include_tests)
    all_py_files = [f for f in all_valid_files if f.suffix == '.py']
    signatures, forward_deps, reverse_deps = build_linkage_graph(root_dir, all_py_files)

    selected_format = format or ('markdown' if compact and not full else 'xml')
    ext_map = {'markdown': 'md', 'json': 'json', 'xml': 'xml'}
    ext = ext_map[selected_format]
    label: str | None = None
    tag = ''

    if entry is not None:
        selected = trace_entry_files(entry, root_dir, all_valid_files, forward_deps, reverse_deps, include_blast_radius=blast_radius)
        files_to_export = sorted(selected)
        resolved_entry = (entry if entry.is_absolute() else root_dir / entry).resolve()
        entry_label = resolved_entry.relative_to(root_dir).as_posix() if resolved_entry.is_relative_to(root_dir) else str(entry)
        tag = re.sub('[^a-zA-Z0-9_-]', '_', entry.stem)
        label = f'Entry: {entry_label}'
    elif section is not None:
        selected = resolve_section_files_via_graph(
            section,
            root_dir,
            all_valid_files,
            signatures,
            forward_deps,
            reverse_deps,
            include_blast_radius=blast_radius,
        )
        files_to_export = sorted(selected)
        tag = re.sub('[^a-zA-Z0-9_-]', '_', section)
        label = f'Section: {section}'
    elif dir is not None:
        target_dir = (dir if dir.is_absolute() else root_dir / dir).resolve()
        if not target_dir.is_dir():
            raise NotADirectoryError(f'Directory does not exist: {target_dir}')
        files_to_export = [f for f in all_valid_files if f.resolve().is_relative_to(target_dir)]
        if not files_to_export:
            raise ExportError(f'No valid files found in {dir}.')
        if target_dir.is_relative_to(root_dir):
            rel_dir = target_dir.relative_to(root_dir).as_posix()
            if rel_dir not in ('', '.'):
                tag = re.sub('[^a-zA-Z0-9_-]', '_', rel_dir)
                label = f'Dir: {rel_dir}'
        else:
            tag = re.sub('[^a-zA-Z0-9_-]', '_', target_dir.name or str(dir).strip('/\\'))
            label = f'Dir: {dir}'
    else:
        files_to_export = all_valid_files

    prefix = 'codebase_linkage' if compact and not full else 'codebase_full' if full else 'codebase'
    default_out_name = f'{prefix}_{tag}.{ext}' if tag else f'{prefix}.{ext}'
    output_path = Path(output) if output is not None else root_dir / default_out_name
    resolved_output = output_path.resolve()
    files_to_export = [f for f in files_to_export if f.resolve() != resolved_output]
    if not files_to_export:
        raise ExportError('No valid files remain to export.')

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if compact and not full:
        if selected_format == 'json':
            content = render_compact_json(files_to_export, root_dir, signatures, forward_deps, reverse_deps)
        elif selected_format == 'xml':
            overview = render_compact_markdown(files_to_export, root_dir, signatures, forward_deps, reverse_deps, label=label)
            content = f'<codebase>\n  <linkage_overview>\n{overview}\n  </linkage_overview>\n</codebase>\n'
        else:
            content = render_compact_markdown(files_to_export, root_dir, signatures, forward_deps, reverse_deps, label=label)
        output_path.write_text(content, encoding='utf-8')
        return (output_path, len(files_to_export))

    if selected_format == 'json':
        files_payload = {
            path.relative_to(root_dir).as_posix(): _read_cleaned(path, strip_comments=strip_comments)
            for path in files_to_export
        }
        payload: dict[str, object] = {}
        if full:
            payload['linkage'] = json.loads(render_compact_json(files_to_export, root_dir, signatures, forward_deps, reverse_deps))['modules']
        if tree:
            payload['tree'] = build_filtered_tree(files_to_export, root_dir)
        payload['files'] = files_payload
        output_path.write_text(json.dumps(payload, indent=2), encoding='utf-8')
        return (output_path, len(files_to_export))

    with output_path.open('w', encoding='utf-8') as out:
        if selected_format == 'xml':
            out.write('<codebase>\n')
            if full:
                out.write('  <linkage_overview>\n')
                out.write(render_compact_markdown(files_to_export, root_dir, signatures, forward_deps, reverse_deps, label=label))
                out.write('\n  </linkage_overview>\n\n')
            if tree:
                out.write('  <file_tree>\n')
                out.write(build_filtered_tree(files_to_export, root_dir))
                out.write('\n  </file_tree>\n\n')
            out.write('  <files>\n')
            for path in files_to_export:
                rel_path = path.relative_to(root_dir).as_posix()
                content = _read_cleaned(path, strip_comments=strip_comments)
                out.write(f'    <file path="{rel_path}">\n{content}\n    </file>\n')
            out.write('  </files>\n</codebase>\n')
        else:
            if full:
                out.write(render_compact_markdown(files_to_export, root_dir, signatures, forward_deps, reverse_deps, label=label))
                out.write('\n---\n\n')
            header_tag = f' ({label})' if label else ''
            out.write(f'# Implementation Source Files{header_tag}\n\n')
            if tree:
                out.write('## Structure\n```text\n')
                out.write(build_filtered_tree(files_to_export, root_dir))
                out.write('\n```\n\n')
            out.write('## Files\n\n')
            for path in files_to_export:
                rel_path = path.relative_to(root_dir).as_posix()
                lang = {'sh': 'bash', 'yml': 'yaml'}.get(path.suffix.lstrip('.'), path.suffix.lstrip('.'))
                content = _read_cleaned(path, strip_comments=strip_comments)
                fence = '````' if '```' in content else '```'
                out.write(f'### `{rel_path}`\n{fence}{lang}\n{content}\n{fence}\n\n')
    return (output_path, len(files_to_export))


def export(
    section: Annotated[str | None, 'Query matching file path, class, function, or constant'] = None,
    dir: Annotated[Path | None, 'Export only files inside this subdirectory'] = None,
    entry: Annotated[Path | None, 'Trace transitive imports starting from an entrypoint .py file'] = None,
    compact: Annotated[bool, 'Export only the linkage & signature graph without source code'] = False,
    full: Annotated[bool, 'Include linkage overview at the top followed by full source code'] = False,
    format: Annotated[Literal['xml', 'markdown', 'json'] | None, 'Output format (default: xml for code, markdown for --compact)'] = None,
    output: Annotated[Path | None, 'Output file path'] = None,
    strip_comments: Annotated[bool, 'Strip comments and docstrings from Python files'] = True,
    tree: Annotated[bool, 'Include directory tree structure'] = True,
    blast_radius: Annotated[bool, 'Include downstream files impacted by --section or --entry'] = True,
    include_tests: Annotated[bool, 'Include tests/ directory'] = False,
    root: Annotated[Path | None, 'Override detected project root'] = None,
) -> None:
    """Export codebase source or its signature/import linkage graph to a file."""
    out_path, count = export_codebase(
        section=section,
        dir=dir,
        entry=entry,
        compact=compact,
        full=full,
        format=format,
        output=output,
        strip_comments=strip_comments,
        tree=tree,
        blast_radius=blast_radius,
        include_tests=include_tests,
        root=root,
    )
    mode = 'compact linkage graph' if compact and not full else 'hybrid' if full else 'full'
    print(f'Exported {mode} context ({count} files) -> {out_path}')


def cli() -> None:
    auto_cli(export, prog='gdrlab export')


if __name__ == '__main__':
    cli()