"""Fetch and convert sources: arXiv (API metadata + HTML), web pages, local PDFs (optional pymupdf4llm). Network via urllib."""
from __future__ import annotations

import hashlib
import html as htmllib
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .convert import html_to_markdown, latexml_to_markdown, outline
from .store import LibraryError

USER_AGENT = 'gdr-lib/0.2 (personal research library; python urllib)'
ATOM = {'a': 'http://www.w3.org/2005/Atom'}
NEW_ID = re.compile(r'(\d{4}\.\d{4,5})(v\d+)?')
OLD_ID = re.compile(r'([a-z][a-z\-]*(?:\.[A-Z]{2})?/\d{7})(v\d+)?')
PDF_WARNING = 'converted from PDF: headings are heuristic; tables and equations may be garbled'

Fetch = Callable[[str], bytes]


class NotFoundError(LibraryError):
    """The remote resource does not exist (HTTP 404)."""


def http_get(url: str, timeout: float = 30) -> bytes:
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # fixed https URLs only
            return response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise NotFoundError(f'not found: {url}') from exc
        raise LibraryError(f'HTTP {exc.code} for {url}') from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LibraryError(f'network error for {url}: {exc}') from exc


@dataclass
class Converted:
    paper_id: str
    markdown: str
    meta: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def parse_arxiv_id(ref: str) -> tuple[str, str | None]:
    """('1706.03762', 'v7') from an id, 'arxiv:' ref or arxiv.org URL; version is None if not given."""
    text = ref.strip().removeprefix('arXiv:').removeprefix('arxiv:')
    for pattern in (NEW_ID, OLD_ID):
        match = pattern.search(text)
        if match:
            return match.group(1), match.group(2)
    raise LibraryError(f'not an arXiv id or URL: {ref!r}')


def looks_like_arxiv(ref: str) -> bool:
    """An arXiv id, 'arxiv:' reference or arxiv.org URL; other URLs are never arXiv, whatever digits they contain."""
    if WEB_URL.match(ref.strip()):
        host = urllib.parse.urlsplit(ref.strip()).netloc.lower()
        if host != 'arxiv.org' and not host.endswith('.arxiv.org'):
            return False
    elif Path(ref).suffix.lower() == '.pdf' or Path(ref).exists():
        return False
    try:
        parse_arxiv_id(ref)
    except LibraryError:
        return False
    return True


def arxiv_paper_id(arxiv_id: str, version: str) -> str:
    return f'arxiv-{arxiv_id.replace("/", "_")}{version}'


def parse_arxiv_atom(xml_bytes: bytes) -> dict[str, Any]:
    root = ET.fromstring(xml_bytes)
    entry = root.find('a:entry', ATOM)
    if entry is None:
        raise NotFoundError('arXiv API returned no entry')
    def text(tag: str) -> str:
        node = entry.find(tag, ATOM)
        return ' '.join((node.text or '').split()) if node is not None else ''
    entry_id = text('a:id')
    title = text('a:title')
    if not entry_id or title.lower() == 'error':
        raise NotFoundError(f'arXiv API error: {text("a:summary") or "unknown id"}')
    _, version = parse_arxiv_id(entry_id)
    return {
        'title': title,
        'authors': [' '.join((n.text or '').split()) for n in entry.findall('a:author/a:name', ATOM)],
        'published': text('a:published'),
        'updated': text('a:updated'),
        'abstract': text('a:summary'),
        'version': version or 'v1',
    }


def fetch_arxiv(ref: str, fetch: Fetch = http_get) -> Converted:
    arxiv_id, version = parse_arxiv_id(ref)
    query = f'{arxiv_id}{version or ""}'
    meta = parse_arxiv_atom(fetch(f'https://export.arxiv.org/api/query?id_list={query}'))
    version = version or meta['version']
    meta.update(source_type='arxiv', arxiv_id=arxiv_id, version=version, url=f'https://arxiv.org/abs/{arxiv_id}{version}')
    paper_id = arxiv_paper_id(arxiv_id, version)
    warnings: list[str] = []
    try:
        html = fetch(f'https://arxiv.org/html/{arxiv_id}{version}').decode('utf-8', errors='replace')
    except NotFoundError:
        warnings.append('no arXiv HTML version; fell back to the PDF')
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / 'paper.pdf'
            pdf.write_bytes(fetch(f'https://arxiv.org/pdf/{arxiv_id}{version}'))
            markdown, pdf_warnings = pdf_to_markdown(pdf)
        meta['converter'] = 'pymupdf4llm'
        return Converted(paper_id, markdown, meta, warnings + pdf_warnings)
    markdown, html_warnings = latexml_to_markdown(html)
    meta['converter'] = 'arxiv-html'
    if markdown.count('\n') < 20:
        html_warnings.append(f'HTML conversion produced only {markdown.count(chr(10))} lines: check `gdr lib toc`')
    return Converted(paper_id, markdown, meta, warnings + html_warnings)


def pdf_to_markdown(path: Path) -> tuple[str, list[str]]:
    try:
        import pymupdf4llm  # pyright: ignore[reportMissingImports]
    except ImportError as exc:
        raise LibraryError('PDF conversion needs pymupdf4llm (AGPL): python -m pip install "gdr[pdf]"') from exc
    markdown = str(pymupdf4llm.to_markdown(str(path)))  # pyright: ignore[reportUnknownMemberType]
    warnings = [PDF_WARNING]
    if not re.search(r'^#{1,6} ', markdown, flags=re.MULTILINE):
        warnings.append('no headings detected: use `gdr lib read ID --lines a-b`')
    return markdown, warnings


def convert_pdf(path: Path) -> Converted:
    if not path.is_file():
        raise LibraryError(f'no such file: {path}')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    markdown, warnings = pdf_to_markdown(path)
    title_match = re.search(r'^#{1,2} (.+)$', markdown, flags=re.MULTILINE)
    meta = {
        'source_type': 'pdf', 'pdf_path': str(path.resolve()), 'sha256': digest, 'converter': 'pymupdf4llm',
        'title': title_match.group(1).strip('* ') if title_match else path.stem, 'authors': [], 'published': '', 'abstract': '',
    }
    if not title_match:
        warnings.append('no title heading found: title set to the file name')
    return Converted(f'pdf-{digest[:8]}', markdown, meta, warnings)


# ---------------------------------------------------------------------------- web pages

WEB_URL = re.compile(r'https?://', re.IGNORECASE)
FRONT_MATTER = re.compile(r'\A\ufeff?---[ \t]*\n.*?\n---[ \t]*(?:\n|\Z)', re.DOTALL)
TITLE_TAG = re.compile(r'<title[^>]*>(.*?)</title>', re.IGNORECASE | re.DOTALL)
FIRST_HEADING = re.compile(r'^#{1,6} +(.+?)\s*$', re.MULTILINE)
ABSTRACT_CHARS = 300
SLUG_CHARS = 50


def looks_like_web(ref: str) -> bool:
    """An http(s) URL that is not an arXiv reference."""
    return bool(WEB_URL.match(ref.strip())) and not looks_like_arxiv(ref)


def web_paper_id(url: str) -> str:
    """'web-' + readable slug of host and path + first 6 hex digits of sha256(url without fragment)."""
    url = urllib.parse.urldefrag(url.strip())[0]
    parts = urllib.parse.urlsplit(url)
    path = re.sub(r'\.(?:html?|md|php|aspx?)$', '', parts.path, flags=re.IGNORECASE)
    slug = re.sub(r'[^a-z0-9]+', '-', f'{parts.netloc.removeprefix("www.")}{path}'.lower()).strip('-')
    tokens = slug.split('-') or ['page']
    while len('-'.join(tokens)) > SLUG_CHARS and len(tokens) > 2:
        del tokens[1]  # keep the host's first label and the path's tail
    slug = '-'.join(tokens)[:SLUG_CHARS].strip('-') or 'page'
    return f'web-{slug}-{hashlib.sha256(url.encode("utf-8")).hexdigest()[:6]}'


def _is_html(text: str) -> bool:
    head = text[:2048].lower()
    return '<!doctype html' in head or '<html' in head


def _first_paragraph(markdown: str) -> str:
    for block in re.split(r'\n\s*\n', markdown):
        text = ' '.join(block.split())
        if text and not text.startswith(('#', '```', '|')):
            return text if len(text) <= ABSTRACT_CHARS else text[: ABSTRACT_CHARS - 3].rsplit(' ', 1)[0] + '...'
    return ''


def fetch_web(url: str, fetch: Fetch = http_get) -> Converted:
    url = urllib.parse.urldefrag(url.strip())[0]
    text = fetch(url).decode('utf-8', errors='replace')
    title = ''
    if _is_html(text):
        markdown, warnings = html_to_markdown(text)
        converter = 'html'
        match = TITLE_TAG.search(text)
        title = ' '.join(htmllib.unescape(match.group(1)).split()) if match else ''
    else:
        markdown, warnings = FRONT_MATTER.sub('', text, count=1).strip() + '\n', []
        converter = 'markdown'
    if not title:
        heading = FIRST_HEADING.search(markdown)
        path = urllib.parse.urlsplit(url)
        title = heading.group(1).strip('* ') if heading else (path.path.strip('/') or path.netloc)
    lines = markdown.strip().count('\n') + 1 if markdown.strip() else 0
    if lines < 5:
        warnings.append(f'only {lines} lines: the page may need JavaScript or be mostly navigation')
    if not outline(markdown):
        warnings.append('no headings found: use `gdr lib read ID --lines a-b`')
    meta = {
        'source_type': 'web', 'url': url, 'title': title, 'authors': [], 'published': '',
        'abstract': _first_paragraph(markdown), 'converter': converter,
    }
    return Converted(web_paper_id(url), markdown, meta, warnings)
