"""Library storage: one folder per paper (source.md, notes.md, meta.json), an FTS5 index and index.md. Stdlib only."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .convert import Heading, outline

SOURCE = 'source.md'
NOTES = 'notes.md'
META = 'meta.json'
INDEX_DB = 'index.sqlite'
INDEX_MD = 'index.md'

NOTE_SECTIONS: tuple[str, ...] = ('TL;DR', 'Claims', 'Method', 'Evidence', 'Caveats', 'Relevance', 'Verdict', 'Open questions')
NOTE_REQUIRED: tuple[str, ...] = ('TL;DR', 'Claims', 'Verdict')
CITE_RE = re.compile(r'§\s*[\w.]+|\bL\d+(?:\s*-\s*\d+)?')
NOTES_MAX_CHARS = 12000
TLDR_MAX_CHARS = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY, title TEXT, authors TEXT, year TEXT, tags TEXT, tldr TEXT, has_notes INTEGER, added TEXT
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
    paper_id UNINDEXED, kind UNINDEXED, section UNINDEXED, start UNINDEXED, stop UNINDEXED, text,
    tokenize = 'porter unicode61'
);
"""


class LibraryError(ValueError):
    """A library operation failed; the message says what to do."""


def default_root() -> Path:
    env = os.environ.get('GDR_LIBRARY')
    return Path(env).expanduser() if env else Path.home() / 'gdr-library'


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


@dataclass
class Hit:
    paper_id: str
    kind: str
    section: str
    start: int
    stop: int
    snippet: str


class Library:
    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or default_root()).resolve()

    # ------------------------------------------------------------------ papers
    def paper_dir(self, paper_id: str) -> Path:
        return self.root / paper_id

    def ids(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if (p / META).is_file())

    def resolve(self, ref: str) -> str:
        """Paper id from an exact id, a bare arXiv id (any version) or a unique prefix."""
        ref = ref.strip()
        ids = self.ids()
        if ref in ids:
            return ref
        candidates = [i for i in ids if i.startswith((ref, f'arxiv-{ref}'))]
        if len(candidates) == 1:
            return candidates[0]
        if not candidates:
            raise LibraryError(f'no paper matches {ref!r}; see `gdr lib list`')
        raise LibraryError(f'{ref!r} is ambiguous: {", ".join(candidates[:8])}')

    def meta(self, paper_id: str) -> dict[str, Any]:
        return json.loads((self.paper_dir(paper_id) / META).read_text(encoding='utf-8'))

    def write_meta(self, paper_id: str, meta: dict[str, Any]) -> None:
        (self.paper_dir(paper_id) / META).write_text(json.dumps(meta, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    def source_lines(self, paper_id: str) -> list[str]:
        return (self.paper_dir(paper_id) / SOURCE).read_text(encoding='utf-8').splitlines()

    def save_paper(self, paper_id: str, markdown: str, meta: dict[str, Any]) -> dict[str, Any]:
        """Write source.md + meta.json (with outline and size) and index the paper."""
        folder = self.paper_dir(paper_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / SOURCE).write_text(markdown, encoding='utf-8')
        meta = {**meta, 'id': paper_id, 'lines': markdown.count('\n'), 'chars': len(markdown)}
        meta['outline'] = [h.to_dict() for h in outline(markdown)]
        meta.setdefault('added', now())
        self.write_meta(paper_id, meta)
        self.reindex(paper_id)
        return meta

    # ------------------------------------------------------------------ notes
    def write_notes(self, paper_id: str, text: str) -> list[str]:
        """Validate and save notes.md; returns warnings. Raises LibraryError (writing nothing) on problems."""
        problems, warnings = validate_notes(text, self.meta(paper_id))
        if problems:
            raise LibraryError('notes not written:\n' + '\n'.join(f'  - {p}' for p in problems))
        (self.paper_dir(paper_id) / NOTES).write_text(text.strip() + '\n', encoding='utf-8')
        self.reindex(paper_id)
        return warnings

    def notes_sections(self, paper_id: str) -> dict[str, str]:
        path = self.paper_dir(paper_id) / NOTES
        return _split_sections(path.read_text(encoding='utf-8')) if path.is_file() else {}

    # ------------------------------------------------------------------ index
    def _db(self) -> sqlite3.Connection:
        self.root.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.root / INDEX_DB)
        try:
            conn.executescript(SCHEMA)
        except sqlite3.OperationalError as exc:
            conn.close()
            raise LibraryError(f'SQLite FTS5 unavailable in this Python ({exc}); gdr lib needs it') from exc
        return conn

    def reindex(self, paper_id: str) -> None:
        meta = self.meta(paper_id)
        notes = self.notes_sections(paper_id)
        tldr = ' '.join(notes.get('TL;DR', '').split())
        with closing(self._db()) as conn, conn:
            conn.execute('DELETE FROM chunks WHERE paper_id = ?', (paper_id,))
            conn.execute(
                'INSERT OR REPLACE INTO papers VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (paper_id, meta.get('title', ''), ', '.join(meta.get('authors', [])), str(meta.get('published', ''))[:4],
                 ','.join(meta.get('tags', [])), tldr, int(bool(notes)), meta.get('added', '')),
            )
            conn.executemany('INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?)', list(self._chunks(paper_id, meta)))
        self.write_index_md()

    def _chunks(self, paper_id: str, meta: dict[str, Any]) -> Iterator[tuple[str, str, str, int, int, str]]:
        head = ' '.join([meta.get('title', ''), ', '.join(meta.get('authors', [])), meta.get('abstract', ''), ' '.join(meta.get('tags', []))])
        yield (paper_id, 'meta', 'title/abstract', 0, 0, head)
        notes_path = self.paper_dir(paper_id) / NOTES
        if notes_path.is_file():
            note_lines = notes_path.read_text(encoding='utf-8').splitlines()
            for head_ in outline('\n'.join(note_lines)):
                if head_.level == 2:
                    body = '\n'.join(note_lines[head_.start : head_.end])
                    yield (paper_id, 'notes', head_.title, head_.start, head_.end, body)
        lines = self.source_lines(paper_id)
        heads = [Heading(**h) for h in meta.get('outline', [])]
        # leaf chunks: each heading up to the next heading of any level (text before the first heading too)
        starts = [1] + [h.start for h in heads] if not heads or heads[0].start > 1 else [h.start for h in heads]
        titles = {h.start: h.title for h in heads}
        for idx, start in enumerate(starts):
            stop = (starts[idx + 1] - 1) if idx + 1 < len(starts) else len(lines)
            body = '\n'.join(lines[start - 1 : stop])
            if body.strip():
                yield (paper_id, 'source', titles.get(start, '(front matter)'), start, stop, body)

    def rebuild(self) -> int:
        (self.root / INDEX_DB).unlink(missing_ok=True)
        ids = self.ids()
        for paper_id in ids:
            self.reindex(paper_id)
        if not ids:
            self.write_index_md()
        return len(ids)

    def search(self, query: str, scopes: list[tuple[str, ...]], limit: int = 10) -> tuple[list[Hit], str, tuple[str, ...]]:
        """FTS search over chunk kinds. Tries all terms in each scope in order, then any term in all scopes.

        Returns (hits, mode, scope searched)."""
        terms = re.findall(r'\w+', query, flags=re.UNICODE)
        if not terms:
            raise LibraryError('empty query')
        attempts = [('all terms', ' AND ', scope) for scope in scopes]
        if len(terms) > 1:
            attempts.append(('any term', ' OR ', tuple(k for scope in scopes for k in scope)))
        with closing(self._db()) as conn:
            for mode, joiner, kinds in attempts:
                placeholders = ','.join('?' * len(kinds))
                sql = (
                    "SELECT paper_id, kind, section, start, stop, snippet(chunks, 5, '[', ']', ' ... ', 14) FROM chunks "
                    f'WHERE chunks MATCH ? AND kind IN ({placeholders}) ORDER BY bm25(chunks) LIMIT ?'
                )
                rows = conn.execute(sql, (joiner.join(f'"{t}"' for t in terms), *kinds, limit)).fetchall()
                if rows:
                    return [Hit(r[0], r[1], r[2], int(r[3]), int(r[4]), ' '.join(str(r[5]).split())) for r in rows], mode, kinds
        return [], 'any term', tuple(k for scope in scopes for k in scope)

    def papers(self) -> list[dict[str, Any]]:
        with closing(self._db()) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute('SELECT * FROM papers ORDER BY added DESC')]

    def write_index_md(self) -> None:
        lines = ['# gdr library', '', 'One line per paper: id | year | title | tags | TL;DR. Generated; do not edit.', '']
        for p in self.papers():
            tags = f' [{p["tags"]}]' if p['tags'] else ''
            tldr = p['tldr'] or '(no notes)'
            lines.append(f'- `{p["id"]}` | {p["year"]} | {p["title"]}{tags} | {tldr}')
        (self.root / INDEX_MD).write_text('\n'.join(lines) + '\n', encoding='utf-8')


def _split_sections(text: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []
    for line in text.splitlines():
        if line.startswith('## '):
            if current is not None:
                sections[current] = '\n'.join(buf).strip()
            heading = line[3:].strip()
            current = next((s for s in NOTE_SECTIONS if heading.lower().startswith(s.lower())), heading)
            buf = []
        elif current is not None:
            buf.append(line)
    if current is not None:
        sections[current] = '\n'.join(buf).strip()
    return sections


def validate_notes(text: str, meta: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(problems, warnings) for a notes.md text against the template and the paper's size."""
    problems: list[str] = []
    warnings: list[str] = []
    sections = _split_sections(text)
    for name in NOTE_REQUIRED:
        if not sections.get(name):
            problems.append(f'missing or empty required section "## {name}"')
    tldr = sections.get('TL;DR', '')
    if tldr and (len(tldr.splitlines()) > 1 or len(tldr) > TLDR_MAX_CHARS):
        problems.append(f'TL;DR must be one line of at most {TLDR_MAX_CHARS} chars (it becomes the index line)')
    claims = [line for line in sections.get('Claims', '').splitlines() if line.lstrip().startswith(('-', '*'))]
    uncited = [c.strip()[:60] for c in claims if not CITE_RE.search(c)]
    if uncited:
        problems.append(f'{len(uncited)} claim(s) without a § or L<line> citation, e.g. "{uncited[0]}"')
    if sections.get('Claims') and not claims:
        problems.append('Claims must be a bullet list, each bullet citing § or L<line>')
    if len(text) > NOTES_MAX_CHARS:
        problems.append(f'notes are {len(text)} chars (limit {NOTES_MAX_CHARS}); condense')
    unknown = [s for s in sections if s not in NOTE_SECTIONS]
    if unknown:
        warnings.append(f'sections not in the template: {", ".join(unknown)}')
    missing = [s for s in NOTE_SECTIONS if s not in sections and s not in NOTE_REQUIRED]
    if missing:
        warnings.append(f'optional sections missing: {", ".join(missing)}')
    max_line = int(meta.get('lines', 0) or 0)
    for match in re.finditer(r'\bL(\d+)', text):
        if max_line and int(match.group(1)) > max_line + 1:
            warnings.append(f'citation L{match.group(1)} is past the end of the source ({max_line} lines)')
            break
    return problems, warnings
