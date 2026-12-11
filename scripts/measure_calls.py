"""Measure per call how much output gdr saves against the usual alternative; --write updates docs/measurements.md."""
from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import random
import statistics
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CHARS_PER_TOKEN = 3.5
READ_LINES = 2000  # Claude Code's Read returns at most 2000 lines, each prefixed with its line number
# Claude Code docs pages that WebFetch returned whole in gdr's own sessions (44-48k chars each, 2026-12-11).
DOCS_PAGES = ['https://code.claude.com/docs/en/settings', 'https://code.claude.com/docs/en/costs',
              'https://code.claude.com/docs/en/prompt-caching', 'https://code.claude.com/docs/en/plugins-reference']
MAP_PACKAGE = 'claude/lib/gdr/tools/library'


@dataclass
class Measurement:
    method: str
    input: str
    naive: int  # chars Claude would get without gdr
    gdr: int  # chars Claude gets with gdr
    naive_how: str
    gdr_how: str

    @property
    def saved(self) -> float:
        return 1 - self.gdr / self.naive


def read_output(path: Path) -> str:
    """What the Read tool returns for a whole file: numbered lines, at most READ_LINES."""
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines()[:READ_LINES]
    return '\n'.join(f'{n:6}\t{line[:2000]}' for n, line in enumerate(lines, 1))


def gdr(*args: str, cwd: Path = REPO) -> str:
    """Output of a gdr command as Claude sees it (stdout and stderr)."""
    proc = subprocess.run([sys.executable, '-m', 'gdr', *args], capture_output=True, text=True, encoding='utf-8',
                          errors='replace', cwd=cwd, check=False)
    return proc.stdout + proc.stderr


def raw(cmd: list[str], cwd: Path) -> str:
    proc = subprocess.run([sys.executable, '-m', *cmd], capture_output=True, text=True, encoding='utf-8',
                          errors='replace', cwd=cwd, check=False)
    return proc.stdout + proc.stderr


# Docs pages: the whole page (what WebFetch returns for these hosts) against the outline plus one median section.
def measure_docs(html_by_url: dict[str, bytes], workdir: Path) -> list[Measurement]:
    from gdr.tools.library.cli import read, toc
    from gdr.tools.library.sources import fetch_web
    from gdr.tools.library.store import Library

    library = workdir / 'library'
    lib = Library(library)
    out = []
    for url, html in html_by_url.items():
        page = fetch_web(url, fetch=lambda _u, body=html: body)
        meta = lib.save_paper(page.paper_id, page.markdown, {**page.meta, 'warnings': page.warnings})
        outline = _capture(lambda pid=page.paper_id: toc(pid, library=library))
        sections = [_capture(lambda pid=page.paper_id, h=h: read(pid, section=h['title'], library=library))
                    for h in meta['outline'] if h.get('title')]
        median = int(statistics.median(len(s) for s in sections)) if sections else 0
        out.append(Measurement('docs page by section', url.rsplit('/', 1)[-1] or url, len(page.markdown),
                               len(outline) + median, 'whole page as markdown',
                               f'gdr fetch outline + median section ({len(sections)} sections)'))
    return out


def _capture(fn: object) -> str:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        fn()  # type: ignore[operator]
    return buffer.getvalue()


# gdr check: raw ruff + pyright + pytest output against failures only, on a repo with planted failures.
def make_check_repo(root: Path, modules: int = 6, tests_per_module: int = 6) -> None:
    pkg = root / 'pkg'
    pkg.mkdir(parents=True)
    (pkg / '__init__.py').write_text('', encoding='utf-8')
    (root / 'tests').mkdir()
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath = ["."]\n', encoding='utf-8')
    for m in range(modules):
        funcs = '\n\n'.join(f'def f{m}_{i}(x: int) -> int:\n    return x * {i} + {m}' for i in range(tests_per_module))
        (pkg / f'mod{m}.py').write_text(f'"""Module {m}."""\n\n\n{funcs}\n', encoding='utf-8')
        tests = '\n\n'.join(f'def test_f{m}_{i}() -> None:\n    assert mod{m}.f{m}_{i}(2) == {2 * i + m}'
                            for i in range(tests_per_module))
        (root / 'tests' / f'test_mod{m}.py').write_text(f'from pkg import mod{m}\n\n\n{tests}\n', encoding='utf-8')
    # Planted problems: two failing tests, an unused import (ruff), a type error (pyright).
    (root / 'tests' / 'test_broken.py').write_text(textwrap.dedent('''\
        import os

        from pkg import mod0


        def test_wrong_value() -> None:
            assert mod0.f0_1(2) == 99


        def test_wrong_type() -> None:
            value: str = mod0.f0_1(2)
            assert value.upper() == '2'
        '''), encoding='utf-8')


def measure_check(workdir: Path, pyright: bool = True) -> Measurement:
    repo = workdir / 'check-repo'
    make_check_repo(repo)
    tools = [['ruff', 'check', '.'], ['pytest']] + ([['pyright', '.']] if pyright else [])
    naive = ''.join(raw(cmd, repo) for cmd in tools)
    flags = [] if pyright else ['--no-pyright']
    mine = gdr('check', *flags, cwd=repo)
    names = ' + '.join(c[0] for c in tools)
    return Measurement('check run', '6 modules, 2 failing tests, 1 lint and 1 type error', len(naive), len(mine),
                       f'raw {names} output', 'gdr check')


# gdr peek: what Read returns for a data file against a bounded preview.
def make_data(workdir: Path, rows: int = 50_000) -> tuple[Path, Path]:
    rng = random.Random(0)
    table = workdir / 'events.csv'
    with table.open('w', newline='', encoding='utf-8') as fh:
        writer = csv.writer(fh)
        writer.writerow(['id', 'timestamp', 'user', 'event', 'value', 'country'])
        for i in range(rows):
            writer.writerow([i, f'2026-01-{1 + i % 28:02d}T{i % 24:02d}:00:00', f'user{rng.randrange(5000)}',
                             rng.choice(['view', 'click', 'buy']), round(rng.random() * 100, 3), rng.choice(['NL', 'BE', 'DE'])])
    log = workdir / 'requests.jsonl'
    with log.open('w', encoding='utf-8') as fh:
        for i in range(rows // 2):
            fh.write(json.dumps({'id': i, 'path': f'/api/v1/items/{rng.randrange(900)}', 'status': rng.choice([200, 200, 404, 500]),
                                 'ms': rng.randrange(5, 900), 'agent': 'Mozilla/5.0 (X11; Linux x86_64)'}) + '\n')
    return table, log


def measure_peek(workdir: Path, rows: int = 50_000) -> list[Measurement]:
    out = []
    for path in make_data(workdir, rows):
        out.append(Measurement('data preview', f'{path.suffix[1:]}, {path.stat().st_size / 1e6:.1f} MB', len(read_output(path)),
                               len(gdr('peek', str(path))), f'Read (first {READ_LINES} lines)', 'gdr peek'))
    return out


# gdr map: reading a package's files whole against its outline plus two 40-line reads at the found line numbers.
def measure_map(package: Path) -> Measurement:
    files = sorted(p for p in package.rglob('*.py') if p.name != '__init__.py')
    naive = sum(len(read_output(p)) for p in files)
    largest = sorted(files, key=lambda p: p.stat().st_size)[-2:]
    targeted = sum(len('\n'.join(read_output(p).splitlines()[:40])) for p in largest)
    return Measurement('code outline', f'{package.relative_to(REPO).as_posix()} ({len(files)} modules)', naive,
                       len(gdr('map', str(package))) + targeted, 'Read every module whole', 'gdr map + 2 reads of 40 lines')


def _pct(saved: float) -> str:
    return f'{100 * saved:.1f}%' if saved > 0.99 else f'{100 * saved:.0f}%'


def render(results: list[Measurement]) -> str:
    rows = ['| Method | Input | Without gdr | With gdr | Saved |', '|---|---|---|---|---|']
    for m in results:
        rows.append(f'| {m.method} | {m.input} | {m.naive:,} chars ({m.naive_how}) | {m.gdr:,} chars ({m.gdr_how}) | {_pct(m.saved)} |')
    return '\n'.join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='also write docs/measurements.md')
    parser.add_argument('--offline', action='store_true', help='skip the live docs pages')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        results: list[Measurement] = []
        if not args.offline:
            from gdr.tools.library.sources import http_get
            results += measure_docs({url: http_get(url) for url in DOCS_PAGES}, work)
        results.append(measure_check(work))
        results += measure_peek(work)
        results.append(measure_map(REPO / MAP_PACKAGE))
    table = render(results)
    print(table)
    if args.write:
        body = (f'# Per-call measurements\n\nWhat Claude gets back from one call, with and without gdr, in characters '
                f'(about {CHARS_PER_TOKEN} per token). Measured per call, not per session: whether a whole session gets '
                f'cheaper is not claimed yet. Regenerate: `python scripts/measure_calls.py --write`.\n\n{table}\n\n'
                '"Without gdr" is what the usual tool returns: WebFetch returns these docs pages whole (44-48k chars '
                'each in our own sessions), Read returns up to 2000 numbered lines, the test tools print their full '
                'output. Docs pages change, so their numbers drift between runs.\n')
        (REPO / 'docs' / 'measurements.md').write_text(body, encoding='utf-8')


if __name__ == '__main__':
    main()
