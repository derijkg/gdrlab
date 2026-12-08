"""arXiv (LaTeXML) HTML -> markdown, and markdown heading outline with line ranges. Stdlib only."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass
from html.parser import HTMLParser

VOID_TAGS = frozenset({'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'})
SKIP_TAGS = frozenset({'script', 'style', 'nav', 'header', 'footer', 'button', 'noscript', 'svg', 'form'})
SKIP_CLASSES = frozenset({'ltx_page_navbar', 'ltx_TOC', 'ltx_toclist', 'ltx_note_mark', 'ltx_note_type', 'ltx_page_logo', 'ltx_pagination'})
BLOCK_TAGS = frozenset({'p', 'li', 'figcaption', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'dt', 'dd', 'blockquote'})
HEADING_RE = re.compile(r'^(#{1,6}) (.+)$')
NUMBER_RE = re.compile(r'^((?:Appendix\s+)?(?:[A-Z]|\d+)(?:\.\d+)*)\.?\s+(.*)$')


@dataclass
class Heading:
    level: int
    title: str
    number: str | None
    start: int  # 1-based line of the heading
    end: int  # last line of the section, subsections included

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class LatexmlToMarkdown(HTMLParser):
    """Convert the article part of an arXiv HTML page. Counts what it drops in ``self.dropped``."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.dropped: Counter[str] = Counter()
        self._buf: list[str] = []
        self._prefix = ''
        self._stack: list[tuple[str, bool, str]] = []  # (tag, skipping, text to emit on close)
        self._in_article = False
        self._seen_article = False
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._rows: list[list[str]] = []
        self._eqn_depth = 0
        self._list_depth = 0

    # -- helpers
    @property
    def _skipping(self) -> bool:
        return bool(self._stack) and self._stack[-1][1]

    def _flush(self) -> None:
        text = ' '.join(''.join(self._buf).split())
        if text:
            self.blocks.append(f'{self._prefix}{text}')
        self._buf = []
        self._prefix = ''

    def _emit(self, text: str) -> None:
        if self._cell is not None:
            self._cell.append(text)
        else:
            self._buf.append(text)

    # -- parser callbacks
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k: v or '' for k, v in attrs}
        classes = set(attr.get('class', '').split())
        if tag == 'article' or 'ltx_document' in classes:
            self._in_article = self._seen_article = True
        skipping = self._skipping or tag in SKIP_TAGS or bool(classes & SKIP_CLASSES)
        suffix = ''
        if not skipping and self._in_article:
            skipping = self._open(tag, attr, classes)
            if 'ltx_note_content' in classes:
                self._emit(' [footnote: ')
                suffix = '] '
        if tag in VOID_TAGS:
            if tag == 'img' and not skipping and self._in_article:
                self.dropped['images (captions kept)'] += 1
            elif tag == 'br' and not skipping and self._in_article:
                self._emit(' ')
            return
        self._stack.append((tag, skipping, suffix))

    def _open(self, tag: str, attr: dict[str, str], classes: set[str]) -> bool:
        """Handle an element that is being kept; return True to skip its subtree instead."""
        if tag == 'math':
            tex = attr.get('alttext', '').strip()
            if not tex:
                self.dropped['math without alttext'] += 1
            elif attr.get('display') == 'block' and self._eqn_depth == 0:
                self._flush()
                self.blocks.append(f'$${tex}$$')
            else:
                self._emit(f'${tex}$' if self._eqn_depth == 0 else f'$${tex}$$ ')
            return True
        if 'ltx_ERROR' in classes:
            self.dropped['LaTeXML conversion errors'] += 1
            return True
        if tag == 'table':
            if 'ltx_eqn_table' in classes or 'ltx_equationgroup' in classes or self._eqn_depth:
                self._flush()
                self._eqn_depth += 1
            else:
                self._flush()
                self._rows = []
        elif tag == 'tr' and not self._eqn_depth:
            self._row = []
        elif tag in ('td', 'th') and self._row is not None and not self._eqn_depth:
            self._cell = []
        elif tag in BLOCK_TAGS and self._cell is None:
            self._flush()
            if tag.startswith('h') and tag[1:].isdigit():
                self._prefix = '#' * int(tag[1]) + ' '
            elif tag == 'li':
                self._prefix = '  ' * max(self._list_depth - 1, 0) + '- '
            elif tag == 'figcaption':
                self._prefix = '> '
        elif tag in ('ul', 'ol'):
            self._list_depth += 1
        return False

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID_TAGS:
            return
        # pop to the matching tag (tolerates unclosed children)
        while self._stack:
            open_tag, skipping, suffix = self._stack.pop()
            if not skipping and self._in_article:
                self._close(open_tag)
                if suffix:
                    self._emit(suffix)
            if open_tag == tag:
                break
        if tag == 'article':
            self._flush()
            self._in_article = False

    def _close(self, tag: str) -> None:
        if tag == 'table':
            if self._eqn_depth:
                self._eqn_depth -= 1
                if not self._eqn_depth:
                    self._flush()
            else:
                self._emit_table()
        elif tag == 'tr' and self._row is not None and not self._eqn_depth:
            if any(c.strip() for c in self._row):
                self._rows.append(self._row)
            self._row = None
        elif tag in ('td', 'th') and self._cell is not None and self._row is not None:
            self._row.append(' '.join(''.join(self._cell).split()).replace('|', '\\|'))
            self._cell = None
        elif tag in BLOCK_TAGS and self._cell is None:
            self._flush()
        elif tag in ('ul', 'ol'):
            self._list_depth = max(self._list_depth - 1, 0)

    def _emit_table(self) -> None:
        if not self._rows:
            return
        width = max(len(r) for r in self._rows)
        rows = [r + [''] * (width - len(r)) for r in self._rows]
        lines = ['| ' + ' | '.join(rows[0]) + ' |', '|' + '---|' * width]
        lines += ['| ' + ' | '.join(r) + ' |' for r in rows[1:]]
        self.blocks.append('\n'.join(lines))
        self._rows = []

    def handle_data(self, data: str) -> None:
        if not self._skipping and self._in_article:
            self._emit(data)


def _normalize_heading(line: str) -> str:
    match = HEADING_RE.match(line)
    if not match:
        return line
    level, text = len(match.group(1)), match.group(2).strip()
    if text.lower() in ('abstract', 'references', 'bibliography'):
        level = 2
    return f'{"#" * level} {text}'


def latexml_to_markdown(html: str) -> tuple[str, list[str]]:
    """Return (markdown, warnings). Warnings list every kind of content dropped, with counts."""
    parser = LatexmlToMarkdown()
    parser.feed(html)
    parser.close()
    parser._flush()  # trailing text
    warnings = [f'{count} {what} dropped' for what, count in sorted(parser.dropped.items())]
    if not parser._seen_article:
        warnings.append('no <article>/ltx_document element found: not an arXiv HTML page?')
    blocks = [_normalize_heading(b) for b in parser.blocks]
    return '\n\n'.join(blocks).strip() + '\n', warnings


def outline(markdown: str) -> list[Heading]:
    """Headings with 1-based line ranges; a section's range includes its subsections."""
    lines = markdown.splitlines()
    found: list[Heading] = []
    in_code = False
    for i, line in enumerate(lines, start=1):
        if line.startswith('```'):
            in_code = not in_code
        match = None if in_code else HEADING_RE.match(line)
        if match:
            text = match.group(2).strip().strip('*').strip()
            number_match = NUMBER_RE.match(text)
            number = number_match.group(1) if number_match and len(number_match.group(1)) <= 16 else None
            found.append(Heading(len(match.group(1)), text, number, i, len(lines)))
    for idx, head in enumerate(found):
        for later in found[idx + 1 :]:
            if later.level <= head.level:
                head.end = later.start - 1
                break
    return found
