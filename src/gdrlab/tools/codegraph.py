"""Python code graph for `gdrlab export`: files, top-level symbols, imports.

Stdlib only. Folders such as .git, .venv and node_modules are pruned during the walk, and each file is parsed once.
"""
from __future__ import annotations

import ast
import os
import sys
from collections import deque
from pathlib import Path
from typing import Any, TypeGuard


class CodeGraphError(ValueError):
    pass


ANY_DEPTH_EXCLUDE_DIRS: frozenset[str] = frozenset({
    '.git', '.hg', '.svn', '.venv', 'venv', 'env', 'ENV', '__pycache__', '.vscode', '.idea',
    '.ipynb_checkpoints', 'wandb', '.pytest_cache', '.ruff_cache', '.mypy_cache', '.tox', '.nox',
    'htmlcov', 'node_modules', '.eggs', 'site-packages',
})
ROOT_ONLY_EXCLUDE_DIRS: frozenset[str] = frozenset({
    'outputs', 'output', 'output_new', 'output_tmp', 'data', 'data_static',
    'notebooks', 'checkpoints', 'checkpoints_tmp', 'best_model', 'evals',
    'old', 'experiments', 'cache', 'reports', 'build', 'dist',
})
EXCLUDE_DIR_PREFIXES: tuple[str, ...] = ('.tmp_', '__pycache__')
EXCLUDE_DIR_SUFFIXES: tuple[str, ...] = ('.egg-info',)
INCLUDE_EXTENSIONS: frozenset[str] = frozenset({
    '.py', '.sh', '.md', '.json', '.yaml', '.yml', '.toml', '.sql',
    '.html', '.css', '.js', '.mjs', '.ts', '.tsx', '.jsx', '.tmpl',
})
EXCLUDE_FILES: frozenset[str] = frozenset({
    'codebase.md', 'codebase.xml', 'codebase.json', 'codebase.yaml',
    'codebase_linkage.md', 'codebase_linkage.json', 'codebase_linkage.xml', 'codebase_linkage.yaml',
    '.DS_Store', 'Thumbs.db', 'README.md', 'TODO.md',
})
EXCLUDE_FILE_PREFIXES: tuple[str, ...] = ('codebase_',)
IGNORED_CONSTANTS: frozenset[str] = frozenset({
    'PROJECT_ROOT', 'PROJECT_DIR', 'ROOT_DIR', 'CACHE_ROOT', 'CACHE_DIR',
    'INPUT_PATH', 'OUTPUT_DIR', 'OUTPUT_ROOT', 'DEFAULT_LOG_DIR',
    'DEFAULT_DATA_PATH', 'DEFAULT_FEATURES_DIR', '__all__',
})
SOURCE_ROOTS: frozenset[str] = frozenset({'src', 'lib', 'app'})

Signatures = dict[str, Any]
Deps = dict[Path, dict[Path, set[str]]]


# --------------------------------------------------------------------------- files


def is_excluded_dir(name: str, *, include_tests: bool = False, is_root_child: bool = False) -> bool:
    if not include_tests and name == 'tests':
        return True
    if name in ANY_DEPTH_EXCLUDE_DIRS:
        return True
    if is_root_child and name in ROOT_ONLY_EXCLUDE_DIRS:
        return True
    return name.startswith(EXCLUDE_DIR_PREFIXES) or name.endswith(EXCLUDE_DIR_SUFFIXES)


def is_excluded_file(name: str) -> bool:
    return name in EXCLUDE_FILES or name.startswith(EXCLUDE_FILE_PREFIXES)


def get_all_valid_files(root_dir: Path, *, include_tests: bool = False) -> list[Path]:
    """Project files with an included extension. Excluded folders are pruned, never walked into."""
    found: list[Path] = []
    for folder, dirs, files in os.walk(root_dir):
        here = Path(folder)
        at_root = here == root_dir
        dirs[:] = [d for d in dirs if not is_excluded_dir(d, include_tests=include_tests, is_root_child=at_root)]
        found += [
            here / f
            for f in files
            if os.path.splitext(f)[1].lower() in INCLUDE_EXTENSIONS and not is_excluded_file(f)
        ]
    return sorted(found)

# --------------------------------------------------------------------------- module names and imports


def _package_base(folder: Path, root_dir: Path, cache: dict[Path, Path]) -> Path:
    """The folder above the topmost package (folder with __init__.py) containing ``folder``; ``folder`` if none."""
    if folder not in cache:
        cache[folder] = (_package_base(folder.parent, root_dir, cache)
                         if folder != root_dir and (folder / '__init__.py').is_file() else folder)
    return cache[folder]


def _dotted(rel: Path) -> str:
    parts = list(rel.with_suffix('').parts)
    if parts and parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def get_module_name_map(root_dir: Path, py_files: list[Path]) -> dict[str, Path]:
    """Dotted import name -> file.

    Each file is named relative to the project root (`claude.lib.gdr.main`) and, as aliases, relative to the folder
    above its topmost package (`gdr.main`, whatever folder the package sits in) and without a leading src/, lib/ or
    app/. A root-relative name wins over an alias of another file.
    """
    names: dict[str, Path] = {}
    aliases: dict[str, Path] = {}
    bases: dict[Path, Path] = {}
    for p in py_files:
        rel = p.relative_to(root_dir)
        if name := _dotted(rel):
            names[name] = p
        if len(rel.parts) > 1 and rel.parts[0] in SOURCE_ROOTS and (alias := _dotted(Path(*rel.parts[1:]))):
            aliases.setdefault(alias, p)
        base = _package_base(p.parent, root_dir, bases)
        if base != p.parent and (alias := _dotted(p.relative_to(base))):
            aliases.setdefault(alias, p)
    for alias, p in aliases.items():
        names.setdefault(alias, p)
    return names


def resolve_import_path(
    import_entry: tuple[str, int],
    current_file: Path,
    root_dir: Path,
    module_map: dict[str, Path],
    *,
    exact: bool = False,
) -> Path | None:
    """Resolve an import to a project file. `exact` disables the fallback to a parent module."""
    mod_name, level = import_entry
    if level > 0:
        current_dir = current_file.parent
        for _ in range(level - 1):
            if current_dir != root_dir:
                current_dir = current_dir.parent
        target_path = current_dir / (mod_name.replace('.', '/') + '.py') if mod_name else current_dir / '__init__.py'
        if target_path.is_file():
            return target_path
        target_dir = current_dir / mod_name.replace('.', '/')
        if (target_dir / '__init__.py').exists():
            return target_dir / '__init__.py'
        return None
    if mod_name in module_map:
        return module_map[mod_name]
    if exact:
        return None
    parts = mod_name.split('.')
    while len(parts) > 1:
        parts.pop()
        sub_mod = '.'.join(parts)
        if sub_mod in module_map:
            return module_map[sub_mod]
    return None


# --------------------------------------------------------------------------- signatures


def get_clean_function_args(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    pos_args = list(getattr(node.args, 'posonlyargs', [])) + list(node.args.args)
    num_defaults = len(node.args.defaults)
    default_offset = len(pos_args) - num_defaults
    arg_strs: list[str] = []
    for idx, arg in enumerate(pos_args):
        if arg.arg in {'self', 'cls'}:
            continue
        name = arg.arg
        if idx >= default_offset:
            default_node = node.args.defaults[idx - default_offset]
            try:
                name += f'={ast.unparse(default_node)}'
            except (ValueError, TypeError, RecursionError):
                name += '=...'
        arg_strs.append(name)
    if node.args.vararg:
        arg_strs.append(f'*{node.args.vararg.arg}')
    for idx, arg in enumerate(node.args.kwonlyargs):
        name = arg.arg
        kw_default = node.args.kw_defaults[idx] if idx < len(node.args.kw_defaults) else None
        if kw_default is not None:
            try:
                name += f'={ast.unparse(kw_default)}'
            except (ValueError, TypeError, RecursionError):
                name += '=...'
        arg_strs.append(name)
    if node.args.kwarg:
        arg_strs.append(f'**{node.args.kwarg.arg}')
    return ', '.join(arg_strs)


def _is_constant_name(node: ast.expr) -> TypeGuard[ast.Name]:
    return isinstance(node, ast.Name) and node.id.isupper() and node.id not in IGNORED_CONSTANTS


def _first_doc_line(node: ast.AST) -> str:
    if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        return ''
    doc = ast.get_docstring(node, clean=True) or ''
    return doc.strip().splitlines()[0].strip() if doc.strip() else ''


def _parse(py_file: Path) -> ast.Module | None:
    try:
        return ast.parse(py_file.read_text(encoding='utf-8'), filename=str(py_file))
    except (SyntaxError, ValueError, OSError) as exc:
        print(f'warning: skipped {py_file}: {type(exc).__name__}: {exc}', file=sys.stderr)
        return None


def compact_signatures(tree: ast.Module | None) -> Signatures:
    """Top-level classes (with methods), functions and UPPER_CASE constants, with lines and first doc lines."""
    empty: Signatures = {'classes': [], 'functions': [], 'constants': [], 'module_doc': ''}
    if tree is None:
        return empty
    classes: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []
    constants: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append({'name': node.name, 'args': get_clean_function_args(node), 'line': node.lineno, 'doc': _first_doc_line(node)})
        elif isinstance(node, ast.ClassDef):
            bases_str = ', '.join(ast.unparse(b) for b in node.bases) if node.bases else ''
            methods = [
                {'name': sub.name, 'args': get_clean_function_args(sub), 'line': sub.lineno, 'doc': _first_doc_line(sub)}
                for sub in node.body
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            classes.append({'name': node.name, 'bases': bases_str, 'methods': methods, 'line': node.lineno, 'doc': _first_doc_line(node)})
        elif isinstance(node, ast.Assign):
            constants += [t.id for t in node.targets if _is_constant_name(t)]
        elif isinstance(node, ast.AnnAssign) and _is_constant_name(node.target):
            constants.append(node.target.id)
    return {'classes': classes, 'functions': functions, 'constants': sorted(set(constants)), 'module_doc': _first_doc_line(tree)}


def parse_compact_signatures(py_file: Path) -> Signatures:
    return compact_signatures(_parse(py_file))


# --------------------------------------------------------------------------- graph


def _build_init_reexport_map(
    trees: dict[Path, ast.Module | None],
    root_dir: Path,
    module_map: dict[str, Path],
) -> dict[Path, dict[str, Path]]:
    reexports: dict[Path, dict[str, Path]] = {}
    for py_file, tree in trees.items():
        if py_file.name != '__init__.py' or tree is None:
            continue
        sym_map: dict[str, Path] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ''
                level = node.level
                for alias in node.names:
                    comb = f'{mod}.{alias.name}' if mod else alias.name
                    target = resolve_import_path((comb, level), py_file, root_dir, module_map, exact=True)
                    if not target:
                        target = resolve_import_path((mod, level), py_file, root_dir, module_map)
                    if target and target != py_file and target.name != '__init__.py':
                        sym_map[alias.asname or alias.name] = target
        if sym_map:
            reexports[py_file] = sym_map
    return reexports


def build_linkage_graph(root_dir: Path, all_py_files: list[Path]) -> tuple[dict[Path, Signatures], Deps, Deps]:
    """(signatures, imports, dependents) for every file; each file is read and parsed once."""
    trees = {f: _parse(f) for f in all_py_files}
    module_map = get_module_name_map(root_dir, all_py_files)
    init_reexports = _build_init_reexport_map(trees, root_dir, module_map)
    signatures = {f: compact_signatures(tree) for f, tree in trees.items()}
    forward_deps: Deps = {f: {} for f in all_py_files}
    reverse_deps: Deps = {f: {} for f in all_py_files}

    def _add_edge(src: Path, dst: Path, sym: str) -> None:
        if dst in forward_deps and dst != src and dst.name != '__init__.py' and src.name != '__init__.py':
            forward_deps[src].setdefault(dst, set()).add(sym)
            reverse_deps[dst].setdefault(src, set()).add(sym)

    for py_file, tree in trees.items():
        if py_file.name == '__init__.py' or tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    target = resolve_import_path((alias.name, 0), py_file, root_dir, module_map)
                    sym_name = alias.asname or alias.name
                    if target and target.name == '__init__.py' and target in init_reexports:
                        for sub_dst in set(init_reexports[target].values()):
                            _add_edge(py_file, sub_dst, sym_name)
                    elif target:
                        _add_edge(py_file, target, sym_name)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ''
                level = node.level
                for alias in node.names:
                    comb = f'{mod}.{alias.name}' if mod else alias.name
                    target = resolve_import_path((comb, level), py_file, root_dir, module_map, exact=True)
                    if target:
                        sym_name = '*'
                    else:
                        target = resolve_import_path((mod, level), py_file, root_dir, module_map)
                        sym_name = alias.name
                    if target and target.name == '__init__.py' and target in init_reexports:
                        reexp = init_reexports[target]
                        if alias.name == '*':
                            for exp_sym, sub_dst in reexp.items():
                                _add_edge(py_file, sub_dst, exp_sym)
                        elif alias.name in reexp:
                            _add_edge(py_file, reexp[alias.name], alias.name)
                    elif target:
                        _add_edge(py_file, target, sym_name)
    return (signatures, forward_deps, reverse_deps)


def expand_graph(seed_files: set[Path], forward_deps: Deps, reverse_deps: Deps, *, include_blast_radius: bool) -> set[Path]:
    """The seeds plus everything they import, transitively; with ``include_blast_radius`` also their dependents."""
    resolved = set(seed_files)
    edges = [forward_deps, reverse_deps] if include_blast_radius else [forward_deps]
    for deps in edges:
        queue = deque(f for f in seed_files if f.suffix == '.py')
        visited = set(queue)
        while queue:
            curr = queue.popleft()
            for dep in deps.get(curr, {}):
                if dep not in visited:
                    visited.add(dep)
                    resolved.add(dep)
                    queue.append(dep)
    return resolved


def resolve_section_files_via_graph(
    query: str,
    root_dir: Path,
    all_files: list[Path],
    signatures: dict[Path, Signatures],
    forward_deps: Deps,
    reverse_deps: Deps,
    *,
    include_blast_radius: bool = True,
    expand: bool = True,
) -> set[Path]:
    """Files whose path or top-level symbol names contain ``query`` (case-insensitive), optionally expanded."""
    query_lower = query.lower()
    seed_files: set[Path] = set()
    for p in all_files:
        if query_lower in p.relative_to(root_dir).as_posix().lower():
            seed_files.add(p)
            continue
        if p.suffix == '.py':
            sig = signatures.get(p, {})
            names = [c['name'] for c in sig.get('classes', [])] + [f['name'] for f in sig.get('functions', [])] + sig.get('constants', [])
            if any(query_lower in name.lower() for name in names):
                seed_files.add(p)
    if not seed_files:
        raise CodeGraphError(f'No files or defined symbols matched query: {query!r}')
    if not expand:
        return seed_files
    return expand_graph(seed_files, forward_deps, reverse_deps, include_blast_radius=include_blast_radius)
