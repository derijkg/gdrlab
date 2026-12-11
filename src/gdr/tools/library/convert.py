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


WEB_SKIP_TAGS = frozenset({'script', 'style', 'noscript', 'svg', 'nav', 'header', 'footer', 'aside', 'form', 'button'})
WEB_SILENT_TAGS = frozenset({'head', 'title', 'template'})  # skipped without being counted as dropped content
WEB_SKIP_ROLES = frozenset({'navigation', 'banner', 'contentinfo', 'complementary', 'search'})  # ARIA landmarks around the content
WEB_BLOCK_TAGS = frozenset({
    'p', 'div', 'section', 'article', 'main', 'ul', 'ol', 'li', 'blockquote', 'figure', 'figcaption', 'tr', 'dl', 'dt', 'dd',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'details', 'summary', 'address', 'fieldset',
})
HEADING_TAGS = frozenset({'h1', 'h2', 'h3', 'h4', 'h5', 'h6'})
LANG_RE = re.compile(r'(?:^|\s)(?:language|lang)-([\w+#-]+)')


class WebToMarkdown(HTMLParser):
    """Convert an ordinary web page to markdown. Counts what it drops in ``self.dropped``."""

    def __init__(self, root: str | None) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []  # (kind, text); kinds: text, li, pre, table
        self.dropped: Counter[str] = Counter()
        self._root = root
        self._root_depth = 0 if root else 1
        self._skip_tag = ''
        self._skip_depth = 0
        self._buf: list[str] = []
        self._prefix = ''
        self._kind = 'text'
        self._lists: list[list[object]] = []  # [tag, counter]
        self._pre: list[str] | None = None
        self._pre_lang = ''
        self._table_depth = 0
        self._rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def _flush(self) -> None:
        text = ' '.join(''.join(self._buf).split())
        self._buf = []
        if text:
            self.blocks.append((self._kind, f'{self._prefix}{text}'))
            self._prefix, self._kind = '', 'text'

    def _emit(self, text: str) -> None:
        (self._cell if self._cell is not None else self._buf).append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_depth:
            if tag == self._skip_tag:
                self._skip_depth += 1
            return
        role = next((v for k, v in attrs if k == 'role'), None) or ''
        # Inside <main> or <article>, a header or footer belongs to the content (it often holds the h1).
        chrome = tag in WEB_SKIP_TAGS and not (tag in ('header', 'footer') and self._root in ('main', 'article'))
        if tag in WEB_SILENT_TAGS or chrome or role in WEB_SKIP_ROLES:
            self._skip_tag, self._skip_depth = tag, 1
            if self._root_depth and (chrome or role in WEB_SKIP_ROLES):
                self.dropped[tag if chrome else f'role={role}'] += 1
            return
        if self._root and tag == self._root:
            self._root_depth += 1
        if not self._root_depth:
            return
        attr = {k: v or '' for k, v in attrs}
        if tag == 'img':
            self.dropped['images'] += 1
        elif self._pre is not None:
            if tag == 'br':
                self._pre.append('\n')
            elif not self._pre_lang and (match := LANG_RE.search(attr.get('class', ''))):
                self._pre_lang = match.group(1)
        elif tag == 'pre':
            self._flush()
            self._pre, self._pre_lang = [], ''
            if match := LANG_RE.search(attr.get('class', '')):
                self._pre_lang = match.group(1)
        elif tag == 'br':
            self._emit(' ' if self._cell is not None else '\n')
        elif tag == 'code':
            self._emit('`')
        elif tag == 'table':
            self._table_depth += 1
            if self._table_depth == 1:
                self._flush()
                self._rows = []
        elif tag == 'tr' and self._table_depth == 1:
            self._row = []
        elif tag in ('td', 'th') and self._table_depth == 1 and self._row is not None:
            self._cell = []
        elif tag in ('ul', 'ol'):
            self._flush()
            self._lists.append([tag, 0])
        elif tag == 'li':
            self._flush()
            if self._lists:
                self._lists[-1][1] = int(str(self._lists[-1][1])) + 1  # per-list item counter
            ordered = bool(self._lists) and self._lists[-1][0] == 'ol'
            marker = f'{self._lists[-1][1]}. ' if ordered else '- '
            self._prefix, self._kind = '  ' * max(len(self._lists) - 1, 0) + marker, 'li'
        elif tag in HEADING_TAGS:
            self._flush()
            self._prefix, self._kind = '#' * int(tag[1]) + ' ', 'text'
        elif tag in WEB_BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if self._skip_depth:
            if tag == self._skip_tag:
                self._skip_depth -= 1
            return
        if not self._root_depth or tag in VOID_TAGS:
            return
        if self._pre is not None:
            if tag == 'pre':
                code = ''.join(self._pre).strip('\n')
                self._pre = None
                if code.strip():
                    self.blocks.append(('pre', f'```{self._pre_lang}\n{code}\n```'))
        elif tag == 'code':
            self._emit('`')
        elif tag == 'table' and self._table_depth:
            self._table_depth -= 1
            if self._table_depth == 0:
                self._emit_table()
        elif tag == 'tr' and self._table_depth == 1 and self._row is not None:
            if any(c.strip() for c in self._row):
                self._rows.append(self._row)
            self._row = None
        elif tag in ('td', 'th') and self._table_depth == 1 and self._cell is not None and self._row is not None:
            self._row.append(' '.join(''.join(self._cell).split()).replace('|', '\\|'))
            self._cell = None
        elif tag in ('ul', 'ol'):
            self._flush()
            if self._lists:
                self._lists.pop()
        elif tag == 'li' or tag in HEADING_TAGS:
            if tag in HEADING_TAGS:
                self._buf = [''.join(self._buf).replace('\u00b6', '')]
            self._flush()
            self._prefix, self._kind = '', 'text'
        elif tag in WEB_BLOCK_TAGS:
            self._flush()
        if self._root and tag == self._root:
            self._root_depth -= 1
            if not self._root_depth:
                self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip_depth or not self._root_depth:
            return
        if self._pre is not None:
            self._pre.append(data)
        else:
            self._emit(data.replace('\u200b', ''))

    def _emit_table(self) -> None:
        if not self._rows:
            return
        width = max(len(r) for r in self._rows)
        rows = [r + [''] * (width - len(r)) for r in self._rows]
        lines = ['| ' + ' | '.join(rows[0]) + ' |', '|' + '---|' * width]
        lines += ['| ' + ' | '.join(r) + ' |' for r in rows[1:]]
        self.blocks.append(('table', '\n'.join(lines)))
        self._rows = []


def html_to_markdown(html: str) -> tuple[str, list[str]]:
    """Return (markdown, warnings) for an ordinary web page: <main>, else <article>, else <body>. Warnings count what was dropped."""
    root = next((t for t in ('main', 'article', 'body') if re.search(rf'<{t}[\s>/]', html, flags=re.IGNORECASE)), None)
    parser = WebToMarkdown(root)
    parser.feed(html)
    parser.close()
    parser._flush()  # trailing text
    parts: list[str] = []
    previous = ''
    for kind, text in parser.blocks:
        parts.append(('\n' if kind == previous == 'li' else '\n\n') + text if parts else text)
        previous = kind
    warnings = [f'{count} {what} dropped' for what, count in sorted(parser.dropped.items())]
    return ''.join(parts).strip() + '\n', warnings
