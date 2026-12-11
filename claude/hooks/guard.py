"""PreToolUse guard: redirect token-expensive reads of data/binary files to `gdr peek`, library papers to `gdr lib`,
and WebFetch of docs sites that return whole pages to `gdr fetch`.

Stdlib only. Fails open: any internal error lets the tool call through.
Blocks by exiting 2 with the reason on stderr (shown to Claude).
Options (in /config, passed to hooks as CLAUDE_PLUGIN_OPTION_*): guard on/off, fetch_hosts. Per call, text files can
still be read with an explicit limit.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path
from urllib.parse import urlsplit

BINARY_PEEKABLE = frozenset({'.parquet', '.pq', '.feather', '.arrow', '.ipc', '.npy', '.npz'})
BINARY_OTHER = frozenset({
    '.pkl', '.pickle', '.joblib', '.pt', '.pth', '.ckpt', '.safetensors', '.onnx', '.h5', '.hdf5',
    '.xlsx', '.xls', '.sqlite', '.db', '.duckdb', '.zip', '.gz', '.bz2', '.xz', '.tar', '.7z',
})
TABULAR_TEXT = frozenset({'.csv', '.tsv', '.tab', '.jsonl', '.ndjson'})
BULK_TEXT = frozenset({'.json', '.log', '.txt', '.xml'})
TABULAR_LIMIT = 64 * 1024
BULK_LIMIT = 256 * 1024
NOTEBOOK_LIMIT = 128 * 1024
DUMP_COMMANDS = frozenset({'cat', 'less', 'more', 'type', 'bat', 'get-content', 'gc'})
SEGMENT_SPLIT = re.compile(r'\|\||&&|[|;\n]')
# Hosts whose pages WebFetch returns whole rather than summarized: measured on gdr's own transcripts (2026-12-11),
# code.claude.com pages came back at 44-48k chars; 25 fetches from other sites returned 0.2-4.5k char summaries.
# Extend with the fetch_hosts option (comma-separated).
WHOLE_PAGE_HOSTS = frozenset({'code.claude.com', 'docs.claude.com', 'platform.claude.com', 'docs.anthropic.com'})


def _size(path: Path) -> int | None:
    try:
        return path.stat().st_size if path.is_file() else None
    except OSError:
        return None


def _mb(n: int) -> str:
    return f'{n / 1024 / 1024:.1f} MB' if n >= 1024 * 1024 else f'{n / 1024:.0f} KB'


def _binary_other(path: Path) -> bool:
    """Binary formats with no gdr preview. A .pth under site-packages is a Python path file (text), not weights."""
    ext = path.suffix.lower()
    return ext in BINARY_OTHER and not (ext == '.pth' and 'site-packages' in (part.lower() for part in path.parts))


def _library_paper(path: Path) -> str | None:
    """Paper id if ``path`` is a gdr library source.md (<library>/<id>/source.md next to index.sqlite)."""
    if path.name == 'source.md' and (path.parent.parent / 'index.sqlite').is_file():
        return path.parent.name
    return None


def _library_hint(paper_id: str) -> str:
    return (f'This is a full paper. Use: gdr lib toc {paper_id}, then gdr lib read {paper_id} --section N | --lines a-b '
            f'(or check notes first: gdr lib read {paper_id} --notes).')


def _peek_hint(path: str) -> str:
    return f'Use: gdr peek "{path}"  (or: python -m gdr peek ...; add --stats for a column profile)'


def check_read(file_path: str, limit: object, cwd: Path) -> str | None:
    path = Path(file_path)
    if not path.is_absolute():
        path = cwd / path
    ext = path.suffix.lower()
    size = _size(path)
    if size is None:
        return None
    paper = _library_paper(path)
    if paper and not limit:
        return f'Blocked full Read of library paper {file_path}. {_library_hint(paper)}'
    if ext in BINARY_PEEKABLE:
        return f'Blocked Read of binary {ext} file {file_path} ({_mb(size)}). {_peek_hint(file_path)}'
    if _binary_other(path):
        return f'Blocked Read of binary {ext} file {file_path} ({_mb(size)}): raw bytes are useless tokens. Inspect it with the appropriate library in a short script.'
    if limit:
        return None
    if ext in TABULAR_TEXT and size > TABULAR_LIMIT:
        return f'Blocked full Read of {file_path} ({_mb(size)}). {_peek_hint(file_path)}  Or Read with offset/limit for specific lines.'
    if ext == '.ipynb' and size > NOTEBOOK_LIMIT:
        return f'Blocked Read of large notebook {file_path} ({_mb(size)}, mostly outputs). Use: gdr peek "{file_path}" [--outputs] [--n 40]'
    if ext in BULK_TEXT and size > BULK_LIMIT:
        hint = f'Use: gdr peek "{file_path}" (json skeleton)' if ext == '.json' else f'Use: gdr peek "{file_path}" --tail --n 80, or Grep'
        return f'Blocked full Read of {file_path} ({_mb(size)}). {hint}  Or Read with offset/limit.'
    return None


def _tokens(segment: str) -> list[str]:
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return segment.split()


def check_bash(command: str, cwd: Path) -> str | None:
    for segment in SEGMENT_SPLIT.split(command):
        toks = _tokens(segment.strip())
        if not toks:
            continue
        prog = Path(toks[0]).name.lower().removesuffix('.exe')
        is_dump = prog in DUMP_COMMANDS
        is_headtail = prog in ('head', 'tail')
        if not (is_dump or is_headtail):
            continue
        for tok in toks[1:]:
            if tok.startswith('-'):
                continue
            path = Path(tok)
            ext = path.suffix.lower()
            if ext in BINARY_PEEKABLE:
                return f'Blocked `{prog}` on binary {ext} file {tok}. {_peek_hint(tok)}'
            if _binary_other(path):
                return f'Blocked `{prog}` on binary {ext} file {tok}: raw bytes are useless tokens.'
            if not is_dump:
                continue
            paper = _library_paper(path if path.is_absolute() else cwd / path)
            if paper:
                return f'Blocked `{prog}` of library paper {tok}. {_library_hint(paper)}'
            size = _size(path if path.is_absolute() else cwd / path)
            if size is None:
                continue
            limit = TABULAR_LIMIT if ext in TABULAR_TEXT else NOTEBOOK_LIMIT if ext == '.ipynb' else BULK_LIMIT
            if size > limit:
                return f'Blocked `{prog}` of {tok} ({_mb(size)}). {_peek_hint(tok)}  Or use head/tail/grep.'
    return None


def check_webfetch(url: str) -> str | None:
    host = (urlsplit(url).hostname or '').lower()
    extra = {h.strip().lower() for h in os.environ.get('CLAUDE_PLUGIN_OPTION_FETCH_HOSTS', '').split(',') if h.strip()}
    if host in WHOLE_PAGE_HOSTS | extra:
        return (f'Blocked WebFetch of {url}: this site\'s pages come back whole (40k+ chars). '
                f'Use: gdr fetch "{url}" (saves it, prints the outline), then gdr lib read ID --section "<heading>".')
    return None


def evaluate(payload: dict[str, object]) -> str | None:
    tool = payload.get('tool_name')
    tool_input = payload.get('tool_input') or {}
    if not isinstance(tool_input, dict):
        return None
    cwd = Path(str(payload.get('cwd') or os.getcwd()))
    if tool == 'Read' and tool_input.get('file_path'):
        return check_read(str(tool_input['file_path']), tool_input.get('limit'), cwd)
    if tool == 'Bash' and tool_input.get('command'):
        return check_bash(str(tool_input['command']), cwd)
    if tool == 'WebFetch' and tool_input.get('url'):
        return check_webfetch(str(tool_input['url']))
    return None


def main() -> int:
    if sys.version_info < (3, 10) or os.environ.get('CLAUDE_PLUGIN_OPTION_GUARD', '').lower() in ('off', '0', 'false'):
        return 0
    try:
        payload = json.load(sys.stdin)
        reason = evaluate(payload)
    except Exception as exc:
        print(f'gdr guard skipped: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 0
    if reason:
        print(f'[gdr guard] {reason}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
