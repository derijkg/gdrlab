from __future__ import annotations

from pathlib import Path

import pytest

from gdr.tools import fetch as fetch_cmd
from gdr.tools.library import cli, sources
from gdr.tools.library.convert import html_to_markdown
from gdr.tools.library.store import Library

PAGE = """<!DOCTYPE html><html><head><title>Widget &amp; Co Docs</title><script>var tracking = 1;</script></head><body>
<header>SITEHEADER</header><nav><ul><li>NAVITEM</li></ul></nav>
<main>
<h1>Widget Guide<a href="#top">&para;</a></h1>
<p>Widgets spin <a href="https://example.com/x">quickly</a> and use <code>spin()</code> calls.</p>
<img src="w.png" alt="widget">
<h2>Install</h2>
<ul><li>Step one<ul><li>Sub step</li></ul></li><li>Step two</li></ul>
<ol><li>First</li><li>Second</li></ol>
<pre><code class="language-python">def spin():
    return   "gyroscope"

print(spin())
</code></pre>
<h2>Options</h2>
<table><tr><th>Name</th><th>Default</th></tr><tr><td>rate</td><td>3</td></tr></table>
<form>FORMTEXT<button>Go</button></form>
</main>
<aside>SIDEBAR</aside><footer>SITEFOOTER</footer>
<script>more()</script></body></html>"""

MARKDOWN = """---
title: Front matter
---
# Markdown Page

Intro text about gyroscope tuning.

## Details

More text here.
Line three.
Line four.
"""


def fake_fetch(pages: dict[str, str]):
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        return pages[url].encode('utf-8')

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


def test_html_to_markdown_content_and_warnings() -> None:
    md, warnings = html_to_markdown(PAGE)
    for dropped in ('SITEHEADER', 'NAVITEM', 'FORMTEXT', 'SIDEBAR', 'SITEFOOTER', 'tracking', 'more()', 'Go'):
        assert dropped not in md
    assert md.startswith('# Widget Guide\n\nWidgets spin quickly and use `spin()` calls.\n')
    assert '## Install' in md and '## Options' in md
    assert '- Step one\n  - Sub step\n- Step two' in md
    assert '1. First\n2. Second' in md
    assert '```python\ndef spin():\n    return   "gyroscope"\n\nprint(spin())\n```' in md
    assert '| Name | Default |\n|---|---|\n| rate | 3 |' in md
    assert '\n\n\n' not in md and 'https://example.com' not in md
    assert warnings == ['1 form dropped', '1 images dropped']  # header/nav/aside/footer are outside <main>


def test_html_to_markdown_counts_dropped_tags_without_main() -> None:
    _, warnings = html_to_markdown(PAGE.replace('<main>', '<div>').replace('</main>', '</div>'))
    assert warnings == [
        '1 aside dropped', '1 footer dropped', '1 form dropped', '1 header dropped', '1 images dropped', '1 nav dropped',
        '1 script dropped',
    ]


def test_fetch_web_html_meta() -> None:
    url = 'https://docs.example.com/guide/widgets.html#intro'
    got = sources.fetch_web(url, fetch=fake_fetch({'https://docs.example.com/guide/widgets.html': PAGE}))
    assert got.meta['title'] == 'Widget & Co Docs' and got.meta['converter'] == 'html'
    assert got.meta['source_type'] == 'web' and got.meta['authors'] == [] and got.meta['published'] == ''
    assert got.meta['url'] == 'https://docs.example.com/guide/widgets.html'
    assert got.meta['abstract'].startswith('Widgets spin quickly')
    assert got.warnings[:2] == ['1 form dropped', '1 images dropped']


def test_fetch_web_markdown_passthrough_strips_front_matter() -> None:
    url = 'https://docs.example.com/page.md'
    got = sources.fetch_web(url, fetch=fake_fetch({url: MARKDOWN}))
    assert got.markdown.startswith('# Markdown Page') and 'title: Front matter' not in got.markdown
    assert got.meta['converter'] == 'markdown' and got.meta['title'] == 'Markdown Page'
    assert got.meta['abstract'] == 'Intro text about gyroscope tuning.'
    assert got.warnings == []


def test_fetch_web_warns_on_thin_pages() -> None:
    url = 'https://example.com/a/b'
    got = sources.fetch_web(url, fetch=fake_fetch({url: 'just one line'}))
    assert any('only 1 lines' in w for w in got.warnings) and any('no headings' in w for w in got.warnings)
    assert got.meta['title'] == 'a/b'


def test_web_paper_id_is_stable_readable_and_distinct() -> None:
    a = sources.web_paper_id('https://docs.python.org/3/library/html.parser.html')
    assert a == sources.web_paper_id('https://docs.python.org/3/library/html.parser.html#x')
    assert a.startswith('web-docs-python-org-3-library-html-parser-')
    assert sources.web_paper_id('https://docs.python.org/3/library/html.parser.html?v=2') != a
    long = sources.web_paper_id('https://www.example.com/' + 'section/' * 20 + 'final-page')
    assert len(long) <= 62 and long.startswith('web-example-') and 'final-page-' in long
    assert all(c.isalnum() and c.islower() or c.isdigit() or c == '-' for c in long)


def test_looks_like_web() -> None:
    assert sources.looks_like_web('https://docs.python.org/3/library/html.parser.html')
    assert not sources.looks_like_web('https://arxiv.org/abs/1706.03762')
    assert not sources.looks_like_web('1706.03762') and not sources.looks_like_web('paper.pdf')
    # digits that look like an arXiv id make a URL arXiv only on arxiv.org
    assert sources.looks_like_web('https://example.com/releases/v2024.12345/notes')
    assert not sources.looks_like_arxiv('https://example.com/releases/v2024.12345/notes')
    assert sources.looks_like_arxiv('https://arxiv.org/pdf/1706.03762v7.pdf')


def test_article_header_kept_and_landmark_regions_dropped() -> None:
    page = ('<html><body><header>Site banner</header><main><header><h1>Real title</h1></header><p>Body text.</p>'
            '<footer>Article footnote</footer></main><footer>Site footer</footer></body></html>')
    markdown, _ = html_to_markdown(page)
    assert '# Real title' in markdown and 'Article footnote' in markdown
    assert 'Site banner' not in markdown and 'Site footer' not in markdown
    sphinx = ('<html><body><div class="related" role="navigation"><p>prev | next</p></div><div role="main"><h1>Doc</h1>'
              '<p>Text.</p></div><div class="sphinxsidebar" role="navigation"><div><h3>Navigation</h3></div><p>Index</p></div>'
              '<p>After the sidebar.</p></body></html>')
    markdown, warnings = html_to_markdown(sphinx)
    assert 'Navigation' not in markdown and 'prev | next' not in markdown and 'Index' not in markdown
    assert '# Doc' in markdown and 'After the sidebar.' in markdown
    assert '2 role=navigation dropped' in warnings


@pytest.fixture
def lib(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Library, list[str]]:
    monkeypatch.setenv('GDR_LIBRARY', str(tmp_path / 'library'))
    pages = {'https://docs.example.com/widgets': PAGE}
    fake = fake_fetch(pages)
    monkeypatch.setattr(cli, 'fetch_web', lambda url: sources.fetch_web(url, fetch=fake))
    return Library(), fake.calls  # type: ignore[attr-defined]


def test_fetch_end_to_end(lib: tuple[Library, list[str]], capsys: pytest.CaptureFixture[str]) -> None:
    library, calls = lib
    url = 'https://docs.example.com/widgets'
    paper_id = sources.web_paper_id(url)

    fetch_cmd.fetch(url, tags=['docs'])
    out = capsys.readouterr().out
    assert f'added {paper_id}' in out and '## Install' not in out and 'Install' in out and 'Options' in out
    assert out.rstrip().endswith('next: gdr lib read ' + paper_id + ' --section "<heading>" | gdr lib search "<terms>"')
    assert out.count('next:') == 1 and 'gdr lib toc' not in out  # the TOC follows, so no second hint
    assert all(out.count(line) == 1 for line in out.splitlines() if line.startswith('WARN:'))
    assert calls == [url]

    fetch_cmd.fetch(url)
    again = capsys.readouterr().out
    assert 'already in library' in again and 'Install' in again and 'added' not in again
    assert calls == [url]  # no second download

    fetch_cmd.fetch(url, refresh=True)
    refreshed = capsys.readouterr().out
    assert f'added {paper_id}' in refreshed and 'tags: docs' in refreshed
    assert calls == [url, url] and library.meta(paper_id)['tags'] == ['docs']

    cli.read(paper_id, section='Options')
    assert '| rate | 3 |' in capsys.readouterr().out
    cli.search('gyroscope')
    assert paper_id in capsys.readouterr().out
