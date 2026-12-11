"""`gdr lib` commands: add, search, toc, read, note, list, doctor. Every read is bounded."""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path
from typing import Annotated, Any

from .convert import Heading
from .sources import convert_pdf, fetch_arxiv, fetch_web, looks_like_arxiv, looks_like_web, web_paper_id
from .store import INDEX_DB, META, NOTE_SECTIONS, NOTES, SOURCE, Library, LibraryError, now

READ_CHARS = 12000
TOC_ROWS = 80


def _lib(library: Path | None) -> Library:
    return Library(library)


def _fail(exc: LibraryError) -> SystemExit:
    return SystemExit(f'gdr lib: {exc}')


def _authors(meta: dict[str, Any], n: int = 3) -> str:
    names = [a.split()[-1] for a in meta.get('authors', []) if a.split()]
    if not names:
        return '-'
    return ', '.join(names[:n]) + (f' (+{len(names) - n})' if len(names) > n else '')


def _heading_label(h: Heading) -> str:
    return f'L{h.start}-{h.end}'.ljust(11) + '  ' * max(h.level - 2, 0) + h.title


def _numbered(lines: list[str], start: int) -> list[str]:
    """Prefix each non-blank line with its 1-based number; blank lines are dropped (they cost tokens)."""
    return [f'{start + i:>5} {line}' for i, line in enumerate(lines) if line.strip()]


def _cap(out: list[str], max_chars: int, resume: str) -> str:
    text = '\n'.join(out)
    if len(text) <= max_chars:
        return text
    cut = text.rfind('\n', 0, max_chars)
    kept = text[: cut if cut > 0 else max_chars]
    last = kept.rsplit('\n', 1)[-1].split(maxsplit=1)
    next_line = int(last[0]) + 1 if last and last[0].isdigit() else None
    hint = f'gdr lib read {resume} --lines {next_line}-...' if next_line else 'narrow with --section or --lines'
    return f'{kept}\n... [truncated at {max_chars} chars; continue: {hint}]'


# ---------------------------------------------------------------------------- commands


def add_paper(source: str, tags: list[str] | None, refresh: bool, lib: Library, *, hints: bool = True) -> str:
    """Add a paper (arXiv, web page or PDF) unless present; print what happened and return its id.

    With ``hints=False`` (for callers that print the TOC next) only the first line is printed: no warnings, no next step.
    """
    def known(paper_id: str) -> str:
        print(f'already in library: {paper_id} (use --refresh to re-fetch)' + (f'. Next: gdr lib toc {paper_id}' if hints else ''))
        return paper_id

    try:
        web_id = web_paper_id(source) if looks_like_web(source) else None
        if web_id and not refresh and (lib.paper_dir(web_id) / META).is_file():  # no network for a known page
            return known(web_id)
        if looks_like_arxiv(source):
            converted = fetch_arxiv(source)
        elif looks_like_web(source):
            converted = fetch_web(source)
        else:
            converted = convert_pdf(Path(source))
        existing = lib.paper_dir(converted.paper_id) / META
        if existing.is_file() and not refresh:
            return known(converted.paper_id)
        old = lib.meta(converted.paper_id) if existing.is_file() else {}
        meta = {**converted.meta, 'warnings': converted.warnings, 'fetched': now()}
        meta['tags'] = sorted(set(old.get('tags', [])) | set(tags or []))
        if old.get('added'):
            meta['added'] = old['added']
        meta = lib.save_paper(converted.paper_id, converted.markdown, meta)
    except LibraryError as exc:
        raise _fail(exc) from None
    year = str(meta.get('published', ''))[:4] or '-'
    print(f'added {converted.paper_id}: {meta["title"]} ({year}), {meta["lines"]} lines, {len(meta["outline"])} headings')
    if hints:
        for warning in converted.warnings:
            print(f'WARN: {warning}')
        print(f'next: gdr lib toc {converted.paper_id}')
    return converted.paper_id


def add(
    source: Annotated[str, 'arXiv id or URL (e.g. 1706.03762, 1706.03762v7), another http(s) web page URL, or a path to a PDF'],
    /,
    tags: Annotated[list[str] | None, 'Tags to attach (space separated)'] = None,
    refresh: Annotated[bool, 'Re-fetch and re-convert even if the paper is already in the library'] = False,
    library: Annotated[Path | None, 'Library folder (default: $GDR_LIBRARY or ~/gdr-library)'] = None,
) -> None:
    """Fetch, convert to markdown, outline and index a paper or web page. Notes and tags survive --refresh."""
    add_paper(source, tags, refresh, _lib(library))


def search(
    query: Annotated[str, 'Words to find (all must match; falls back to any)'],
    /,
    full: Annotated[bool, 'Also search the full text of papers, not just notes and title/abstract'] = False,
    n: Annotated[int, 'Maximum hits'] = 10,
    library: Annotated[Path | None, 'Library folder (default: $GDR_LIBRARY or ~/gdr-library)'] = None,
) -> None:
    """Search notes and title/abstract first, then paper text (--full: all at once). Prints where to read."""
    lib = _lib(library)
    try:
        scopes = [('notes', 'meta', 'source')] if full else [('notes', 'meta'), ('source',)]
        hits, mode, kinds = lib.search(query, scopes, n)
        scope = '+'.join({'notes': 'notes', 'meta': 'abstracts', 'source': 'full text'}[k] for k in kinds)
    except LibraryError as exc:
        raise _fail(exc) from None
    if not hits:
        print(f'no hits for {query!r} in {lib.root}')
        return
    print(f'{len(hits)} hit(s) for {query!r} in {scope}, matching {mode}:')
    for hit in hits:
        where = 'title/abstract' if hit.kind == 'meta' else f'{hit.kind} {hit.section[:50]} L{hit.start}-{hit.stop}'
        print(f'- {hit.paper_id} | {where} | {hit.snippet[:220]}')
    print('read: gdr lib read ID --notes | --section NAME | --lines a-b')


def toc(
    paper: Annotated[str, 'Paper id, bare arXiv id or unique prefix'],
    /,
    library: Annotated[Path | None, 'Library folder (default: $GDR_LIBRARY or ~/gdr-library)'] = None,
) -> None:
    """Title, authors, warnings, TL;DR and the heading outline with line ranges."""
    lib = _lib(library)
    try:
        paper_id = lib.resolve(paper)
    except LibraryError as exc:
        raise _fail(exc) from None
    meta = lib.meta(paper_id)
    notes = lib.notes_sections(paper_id)
    year = str(meta.get('published', ''))[:4] or '-'
    size = f'{meta.get("lines", "?")} lines, {int(meta.get("chars", 0)) // 1000}k chars'
    out = [f'{paper_id} | {meta.get("title", "")} | {_authors(meta)} | {year} | {size} | {meta.get("converter", "?")} | notes: {"yes" if notes else "no"}']
    if meta.get('tags'):
        out.append(f'tags: {", ".join(meta["tags"])}')
    if notes.get('TL;DR'):
        out.append(f'TL;DR: {" ".join(notes["TL;DR"].split())}')
    out += [f'WARN: {w}' for w in meta.get('warnings', [])]
    heads = [Heading(**h) for h in meta.get('outline', [])]
    out += [_heading_label(h) for h in heads[:TOC_ROWS]]
    if len(heads) > TOC_ROWS:
        out.append(f'... {len(heads) - TOC_ROWS} more headings')
    if not heads:
        out.append('(no headings: use --lines)')
    out.append(f'read: gdr lib read {paper_id} --section 3.2 | --lines a-b' + ('' if not notes else ' | --notes'))
    print('\n'.join(out))


def read(
    paper: Annotated[str, 'Paper id, bare arXiv id or unique prefix'],
    /,
    section: Annotated[str | None, 'Section number (3.2) or title prefix (attention)'] = None,
    lines: Annotated[str | None, 'Line range a-b (1-based, inclusive)'] = None,
    notes: Annotated[bool, 'Print the notes instead of the paper'] = False,
    max_chars: Annotated[int, 'Hard cap on printed characters'] = READ_CHARS,
    library: Annotated[Path | None, 'Library folder (default: $GDR_LIBRARY or ~/gdr-library)'] = None,
) -> None:
    """Print one section or a line range, with line numbers (blank lines dropped). Never the whole paper by default."""
    lib = _lib(library)
    try:
        paper_id = lib.resolve(paper)
        if notes:
            path = lib.paper_dir(paper_id) / NOTES
            if not path.is_file():
                raise LibraryError(f'{paper_id} has no notes yet; read the paper with --section, or write notes with `gdr lib note`')
            print(_cap([f'# notes {paper_id}', path.read_text(encoding='utf-8').strip()], max_chars, paper_id))
            return
        source = lib.source_lines(paper_id)
        start, stop, label = _select(lib.meta(paper_id), source, section, lines)
    except LibraryError as exc:
        raise _fail(exc) from None
    out = [f'# {paper_id} {label} (L{start}-{stop} of {len(source)})', *_numbered(source[start - 1 : stop], start)]
    print(_cap(out, max_chars, paper_id))


def _select(meta: dict[str, Any], source: list[str], section: str | None, lines: str | None) -> tuple[int, int, str]:
    if (section is None) == (lines is None):
        raise LibraryError('give exactly one of --section or --lines (see `gdr lib toc ID`)')
    if lines is not None:
        try:
            a, _, b = lines.partition('-')
            start = max(int(a), 1)
            stop = min(int(b) if b and b != '...' else len(source), len(source))
        except ValueError as exc:
            raise LibraryError(f'--lines must look like 120-180, got {lines!r}') from exc
        if start > stop:
            raise LibraryError(f'empty line range {lines!r} (paper has {len(source)} lines)')
        return start, stop, f'lines {start}-{stop}'
    assert section is not None
    heads = [Heading(**h) for h in meta.get('outline', [])]
    want = section.strip().lower().rstrip('.')
    match = next((h for h in heads if h.number and h.number.lower() == want), None)
    if match is None:
        match = next((h for h in heads if h.title.lower().startswith(want)), None)
    if match is None:
        match = next((h for h in heads if want in h.title.lower()), None)
    if match is None:
        raise LibraryError(f'no section matches {section!r}; see `gdr lib toc`')
    return match.start, match.end, f'section "{match.title}"'


def note(
    paper: Annotated[str, 'Paper id, bare arXiv id or unique prefix'],
    source: Annotated[str, 'Markdown file with the notes, or - for stdin'] = '-',
    /,
    library: Annotated[Path | None, 'Library folder (default: $GDR_LIBRARY or ~/gdr-library)'] = None,
) -> None:
    """Validate notes against the template (each claim cites § or L<line>), save notes.md and reindex."""
    lib = _lib(library)
    text = sys.stdin.read() if source == '-' else Path(source).read_text(encoding='utf-8')
    try:
        paper_id = lib.resolve(paper)
        warnings = lib.write_notes(paper_id, text)
    except LibraryError as exc:
        raise _fail(exc) from None
    print(f'wrote {lib.paper_dir(paper_id) / NOTES}')
    for warning in warnings:
        print(f'WARN: {warning}')


def list_papers(
    tag: Annotated[str | None, 'Only papers with this tag'] = None,
    no_notes: Annotated[bool, 'Only papers without notes'] = False,
    library: Annotated[Path | None, 'Library folder (default: $GDR_LIBRARY or ~/gdr-library)'] = None,
) -> None:
    """One line per paper: id | year | title | tags | TL;DR (or "no notes")."""
    lib = _lib(library)
    try:
        papers = lib.papers()
    except LibraryError as exc:
        raise _fail(exc) from None
    if tag:
        papers = [p for p in papers if tag in (p['tags'] or '').split(',')]
    if no_notes:
        papers = [p for p in papers if not p['has_notes']]
    if not papers:
        print(f'no papers in {lib.root}' + (' matching the filter' if tag or no_notes else '; add one with `gdr lib add ARXIV_ID`'))
        return
    for p in papers:
        tags = f' [{p["tags"]}]' if p['tags'] else ''
        print(f'{p["id"]} | {p["year"] or "-"} | {p["title"][:80]}{tags} | {p["tldr"] or "no notes"}')


list_papers.__name__ = 'list'


def doctor(
    rebuild: Annotated[bool, 'Rebuild the search index and index.md from the paper folders'] = False,
    library: Annotated[Path | None, 'Library folder (default: $GDR_LIBRARY or ~/gdr-library)'] = None,
) -> None:
    """Check the library: folders, index consistency, FTS5 and optional converters."""
    lib = _lib(library)
    out = [f'library: {lib.root}']
    try:
        with sqlite3.connect(':memory:') as conn:
            conn.execute('CREATE VIRTUAL TABLE t USING fts5(x)')
        out.append(f'fts5: ok (sqlite {sqlite3.sqlite_version})')
    except sqlite3.OperationalError as exc:
        out.append(f'fts5: MISSING ({exc})')
    out.append(f'pdf converter (pymupdf4llm): {"installed" if importlib.util.find_spec("pymupdf4llm") else "not installed (pip install gdr[pdf])"}')
    ids = lib.ids()
    broken = [i for i in ids if not (lib.paper_dir(i) / SOURCE).is_file()]
    out.append(f'papers: {len(ids)}' + (f'; missing {SOURCE}: {", ".join(broken)}' if broken else ''))
    try:
        if rebuild:
            out.append(f'rebuilt index for {lib.rebuild()} paper(s)')
        elif ids or (lib.root / INDEX_DB).exists():
            indexed = {p['id'] for p in lib.papers()}
            missing, orphans = sorted(set(ids) - indexed), sorted(indexed - set(ids))
            if missing or orphans:
                out.append(f'index out of sync (not indexed: {missing or "-"}, orphans: {orphans or "-"}); run with --rebuild')
            else:
                out.append('index: in sync')
    except LibraryError as exc:
        out.append(f'index: {exc}')
    out.append(f'notes template sections: {", ".join(NOTE_SECTIONS)}')
    print('\n'.join(out))


def main(argv: list[str] | None = None, prog: str = 'gdr lib') -> None:
    from ...core.cli import auto_cli

    auto_cli([add, search, toc, read, note, list_papers, doctor], prog=prog, argv=argv)


if __name__ == '__main__':
    main()
