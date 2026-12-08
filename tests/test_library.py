from __future__ import annotations

import os
from pathlib import Path
from types import ModuleType

import pytest

from gdr.tools.library import cli, sources
from gdr.tools.library.convert import latexml_to_markdown, outline
from gdr.tools.library.store import Library, LibraryError, validate_notes

ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2401.00001v2</id>
    <published>2024-01-01T00:00:00Z</published>
    <updated>2024-02-01T00:00:00Z</updated>
    <title>Tiny   Paper on Widgets</title>
    <summary>We study widgets and find they spin.</summary>
    <author><name>Ada Lovelace</name></author>
    <author><name>Alan Turing</name></author>
  </entry>
</feed>"""

HTML = """<html><head><title>x</title><script>var a = 1;</script></head><body>
<nav class="ltx_page_navbar"><ol class="ltx_toclist"><li>NAVENTRY</li></ol></nav>
<div class="ltx_page_main"><div class="ltx_page_content">
<article class="ltx_document">
<h1 class="ltx_title ltx_title_document">Tiny Paper on Widgets</h1>
<div class="ltx_abstract"><h6 class="ltx_title ltx_title_abstract">Abstract</h6>
<p class="ltx_p">We study widgets.</p></div>
<section id="S1" class="ltx_section">
<h2 class="ltx_title ltx_title_section"><span class="ltx_tag ltx_tag_section">1 </span>Introduction</h2>
<div class="ltx_para"><p class="ltx_p">Widgets spin at rate <math alttext="\\omega" display="inline"><mi>w</mi></math> per second
<span class="ltx_note ltx_role_footnote"><sup class="ltx_note_mark">1</sup><span class="ltx_note_outer"><span class="ltx_note_content">
<sup class="ltx_note_mark">1</sup><span class="ltx_note_type">footnote: </span>Measured twice.</span></span></span>.</p></div>
<figure class="ltx_figure"><img src="x.png"/><figcaption class="ltx_caption">Figure 1: A widget.</figcaption></figure>
</section>
<section id="S2" class="ltx_section">
<h2 class="ltx_title ltx_title_section"><span class="ltx_tag ltx_tag_section">2 </span>Method</h2>
<section id="S2.SS1" class="ltx_subsection">
<h3 class="ltx_title ltx_title_subsection"><span class="ltx_tag ltx_tag_subsection">2.1 </span>Spin model</h3>
<table class="ltx_equation ltx_eqn_table"><tr><td class="ltx_eqn_cell"><math alttext="E=mc^{2}" display="block"><mi>E</mi></math></td>
<td class="ltx_eqn_eqno">(1)</td></tr></table>
<table class="ltx_tabular"><tr><td>Model</td><td>Spin</td></tr><tr><td>A</td><td>3</td></tr></table>
<p class="ltx_p">The gyroscope term dominates. <span class="ltx_ERROR">\\badmacro</span></p>
</section></section>
<section class="ltx_bibliography"><h2 class="ltx_title ltx_title_bibliography">References</h2>
<ul class="ltx_biblist"><li class="ltx_bibitem"><span class="ltx_bibblock">Babbage. Engines. 1837.</span></li></ul></section>
</article></div></div><footer>arXiv footer</footer></body></html>"""


def fake_fetch(url: str) -> bytes:
    if 'export.arxiv.org' in url:
        return ATOM
    if '/html/' in url:
        return HTML.encode('utf-8')
    raise sources.NotFoundError(url)


@pytest.fixture
def lib(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Library:
    monkeypatch.setenv('GDR_LIBRARY', str(tmp_path / 'library'))
    monkeypatch.setattr(cli, 'fetch_arxiv', lambda ref: sources.fetch_arxiv(ref, fetch=fake_fetch))
    return Library()


def test_convert_keeps_text_math_tables_and_reports_drops() -> None:
    md, warnings = latexml_to_markdown(HTML)
    assert 'var a' not in md and 'arXiv footer' not in md and 'NAVENTRY' not in md
    assert '# Tiny Paper on Widgets' in md and '## Abstract' in md and '## 1 Introduction' in md
    assert 'rate $\\omega$ per second [footnote: Measured twice.]' in md
    assert '$$E=mc^{2}$$' in md and '| Model | Spin |' in md and '| A | 3 |' in md
    assert '> Figure 1: A widget.' in md and '- Babbage. Engines. 1837.' in md
    assert warnings == ['1 LaTeXML conversion errors dropped', '1 images (captions kept) dropped']


def test_outline_ranges_include_subsections() -> None:
    md, _ = latexml_to_markdown(HTML)
    heads = {h.title: h for h in outline(md)}
    method, spin = heads['2 Method'], heads['2.1 Spin model']
    assert method.number == '2' and spin.number == '2.1' and spin.level == 3
    assert method.start < spin.start <= spin.end == method.end
    assert heads['References'].level == 2


def test_parse_arxiv_id_forms() -> None:
    assert sources.parse_arxiv_id('1706.03762') == ('1706.03762', None)
    assert sources.parse_arxiv_id('https://arxiv.org/abs/1706.03762v7') == ('1706.03762', 'v7')
    assert sources.parse_arxiv_id('arXiv:hep-th/9901001v1') == ('hep-th/9901001', 'v1')
    assert sources.arxiv_paper_id('hep-th/9901001', 'v1') == 'arxiv-hep-th_9901001v1'
    with pytest.raises(LibraryError):
        sources.parse_arxiv_id('not a paper')


def test_add_toc_read_and_refresh(lib: Library, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add('2401.00001', tags=['widgets'])
    out = capsys.readouterr().out
    assert 'added arxiv-2401.00001v2: Tiny Paper on Widgets (2024)' in out and 'WARN: 1 LaTeXML' in out
    meta = lib.meta('arxiv-2401.00001v2')
    assert meta['authors'] == ['Ada Lovelace', 'Alan Turing'] and meta['tags'] == ['widgets'] and meta['converter'] == 'arxiv-html'
    cli.toc('2401.00001')
    toc = capsys.readouterr().out
    assert 'Lovelace, Turing' in toc and '2.1 Spin model' in toc and 'notes: no' in toc
    cli.read('2401', section='2.1')
    section = capsys.readouterr().out
    assert 'section "2.1 Spin model"' in section and 'gyroscope' in section and 'Introduction' not in section
    assert all(line[:5].strip().isdigit() for line in section.splitlines()[1:])
    cli.add('2401.00001')
    assert 'already in library' in capsys.readouterr().out
    lib.write_notes('arxiv-2401.00001v2', '# n\n## TL;DR\nWidgets spin.\n## Claims\n- They spin (§1).\n## Verdict\nok\n')
    cli.add('2401.00001', tags=['physics'], refresh=True)
    meta = lib.meta('arxiv-2401.00001v2')
    assert meta['tags'] == ['physics', 'widgets'] and lib.notes_sections('arxiv-2401.00001v2')['TL;DR'] == 'Widgets spin.'


def test_read_requires_one_selector_and_caps(lib: Library, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add('2401.00001')
    capsys.readouterr()
    with pytest.raises(SystemExit, match='exactly one'):
        cli.read('2401')
    cli.read('2401', lines='1-999', max_chars=200)
    out = capsys.readouterr().out
    assert 'truncated at 200 chars; continue: gdr lib read arxiv-2401.00001v2 --lines' in out
    with pytest.raises(SystemExit, match='no section matches'):
        cli.read('2401', section='9.9')


def test_search_prefers_notes_then_full_text(lib: Library, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add('2401.00001')
    capsys.readouterr()
    cli.search('gyroscope term')
    out = capsys.readouterr().out
    assert 'in full text, matching all terms' in out and 'source 2.1 Spin model' in out
    lib.write_notes('arxiv-2401.00001v2', '# n\n## TL;DR\nGyroscope dominates.\n## Claims\n- The gyroscope term dominates (§2.1).\n## Verdict\nok\n')
    cli.search('gyroscope term')
    out = capsys.readouterr().out
    assert 'in notes+abstracts' in out and 'notes Claims' in out
    cli.search('gyroscope nonexistentword')
    assert 'matching any term' in capsys.readouterr().out


def test_notes_validation() -> None:
    meta = {'lines': 50}
    problems, _ = validate_notes('## TL;DR\nline one\nline two\n## Claims\n- uncited\n', meta)
    assert any('TL;DR' in p for p in problems) and any('without a §' in p for p in problems)
    assert any('Verdict' in p for p in problems)
    problems, warnings = validate_notes('## TL;DR\nok\n## Claims\n- a (L10-12)\n- b (§3)\n## Verdict\nv\n## Extra\nx\n- c (L900)', meta)
    assert problems == []
    assert any('Extra' in w for w in warnings) and any('L900' in w for w in warnings)


def test_note_writes_nothing_on_problems_and_lists(lib: Library, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    cli.add('2401.00001', tags=['widgets'])
    import io

    monkeypatch.setattr('sys.stdin', io.StringIO('## TL;DR\nx\n'))
    with pytest.raises(SystemExit, match='notes not written'):
        cli.note('2401')
    assert not (lib.paper_dir('arxiv-2401.00001v2') / 'notes.md').exists()
    capsys.readouterr()
    cli.list_papers(no_notes=True)
    assert 'arxiv-2401.00001v2 | 2024 | Tiny Paper on Widgets [widgets] | no notes' in capsys.readouterr().out
    assert 'no notes' in (lib.root / 'index.md').read_text(encoding='utf-8')


def test_resolve_and_doctor(lib: Library, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(LibraryError, match='no paper matches'):
        lib.resolve('2401')
    cli.add('2401.00001')
    (lib.root / 'index.sqlite').unlink()
    capsys.readouterr()
    cli.doctor()
    assert 'index out of sync' in capsys.readouterr().out
    cli.doctor(rebuild=True)
    assert 'rebuilt index for 1 paper(s)' in capsys.readouterr().out


def test_pdf_without_converter_is_a_clear_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf = tmp_path / 'p.pdf'
    pdf.write_bytes(b'%PDF-1.4')
    monkeypatch.setitem(__import__('sys').modules, 'pymupdf4llm', None)
    with pytest.raises(LibraryError, match='pymupdf4llm'):
        sources.convert_pdf(pdf)


def test_guard_blocks_full_read_of_library_paper(lib: Library, guard: ModuleType) -> None:
    cli.add('2401.00001')
    source = lib.paper_dir('arxiv-2401.00001v2') / 'source.md'
    reason = guard.evaluate({'tool_name': 'Read', 'tool_input': {'file_path': str(source)}, 'cwd': str(lib.root)})
    assert reason and 'gdr lib toc arxiv-2401.00001v2' in reason
    assert guard.evaluate({'tool_name': 'Read', 'tool_input': {'file_path': str(source), 'limit': 40}, 'cwd': str(lib.root)}) is None
    cat = guard.evaluate({'tool_name': 'Bash', 'tool_input': {'command': f'cat "{source}"'}, 'cwd': str(lib.root)})
    assert cat and 'library paper' in cat


@pytest.mark.network
@pytest.mark.skipif(os.environ.get('GDR_NETWORK_TESTS') != '1', reason='set GDR_NETWORK_TESTS=1 to hit arxiv.org')
def test_live_arxiv_html(tmp_path: Path) -> None:
    converted = sources.fetch_arxiv('1706.03762v7')
    heads = outline(converted.markdown)
    assert converted.meta['title'] == 'Attention Is All You Need'
    assert any(h.number == '3.2.1' for h in heads) and len(converted.markdown) > 20000
