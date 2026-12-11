"""Copy the stdlib-only gdr core into the plugin (claude/lib/gdr); --check lists differences instead of writing."""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / 'src' / 'gdr'
DEST = REPO / 'claude' / 'lib' / 'gdr'
# Modules copied verbatim. Everything here imports only the standard library at module level.
BUNDLE = [
    '__main__.py', 'main.py',
    'core/__init__.py', 'core/cli/__init__.py', 'core/cli/binding.py', 'core/cli/dispatch.py', 'core/cli/types.py',
    'core/config.py', 'core/paths.py', 'core/repro.py',
    'tools/__init__.py', 'tools/check.py', 'tools/export.py', 'tools/fetch.py', 'tools/handoff.py', 'tools/map.py',
    'tools/peek.py', 'tools/scripts.py', 'tools/tabular.py', 'tools/tokens.py',
    'tools/library/__init__.py', 'tools/library/cli.py', 'tools/library/convert.py', 'tools/library/sources.py',
    'tools/library/store.py',
]
# The package __init__ imports the run machinery (workflow, logging); the bundle needs none of it.
INIT = '"""gdr as bundled with the Claude Code plugin: the token-saving commands only (see scripts/build_plugin.py)."""\n'


def expected() -> dict[str, str]:
    """Relative path -> content the bundle should have."""
    files = {rel: (SOURCE / rel).read_text(encoding='utf-8') for rel in BUNDLE}
    files['__init__.py'] = INIT
    return files


def differences(dest: Path = DEST) -> list[str]:
    """Files missing, stale or extra in ``dest`` (ignoring __pycache__)."""
    want = expected()
    have = {p.relative_to(dest).as_posix() for p in dest.rglob('*.py') if '__pycache__' not in p.parts} if dest.is_dir() else set()
    out = [f'missing: {rel}' for rel in sorted(set(want) - have)]
    out += [f'stale: {rel}' for rel in sorted(set(want) & have) if (dest / rel).read_text(encoding='utf-8') != want[rel]]
    out += [f'extra: {rel}' for rel in sorted(have - set(want))]
    return out


def build(dest: Path = DEST) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    for rel, text in expected().items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='list differences and exit 1 if any, without writing')
    args = parser.parse_args()
    if args.check:
        diffs = differences()
        print('\n'.join(diffs) or 'bundle up to date')
        sys.exit(1 if diffs else 0)
    build()
    print(f'bundled {len(BUNDLE) + 1} files into {DEST.relative_to(REPO).as_posix()}')


if __name__ == '__main__':
    main()
