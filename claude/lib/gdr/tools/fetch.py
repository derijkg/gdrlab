"""`gdr fetch URL`: save a web page into the paper library and print its table of contents."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

from .library.cli import add_paper, toc
from .library.store import Library


def fetch(
    url: Annotated[str, 'Web page URL (documentation page, markdown file) or arXiv id'],
    /,
    refresh: Annotated[bool, 'Re-fetch even if the page is already in the library (tags are kept)'] = False,
    tags: Annotated[list[str] | None, 'Tags to attach (space separated)'] = None,
    library: Annotated[Path | None, 'Library folder (default: $GDR_LIBRARY or ~/gdr-library)'] = None,
) -> None:
    """Save a web page in the library and print its outline; read it by section instead of WebFetch."""
    paper_id = add_paper(url, tags, refresh, Library(library), hints=False)
    toc(paper_id, library=library)
    print(f'next: gdr lib read {paper_id} --section "<heading>" | gdr lib search "<terms>"')
