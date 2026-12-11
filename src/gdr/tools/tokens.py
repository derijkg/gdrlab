"""Show where a Claude Code session's tokens went: requests, context per request, history by source, reset simulation."""
from __future__ import annotations

import json
import re
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

PROJECTS = Path.home() / '.claude' / 'projects'
LIST_LIMIT = 10
SOURCE_LIMIT = 10
PREVIEW_CHARS = 90


class TokensError(ValueError):
    pass


def project_slug(cwd: Path) -> str:
    """Claude Code's transcript folder name for a working directory (lower-cased for matching)."""
    return re.sub(r'[^A-Za-z0-9]', '-', str(cwd)).lower()


def project_sessions(cwd: Path | None = None) -> list[Path]:
    """Transcripts of the current project, most recently modified first."""
    slug = project_slug(cwd or Path.cwd())
    folders = [d for d in PROJECTS.iterdir() if d.is_dir() and d.name.lower() == slug] if PROJECTS.is_dir() else []
    files = [f for d in folders for f in d.glob('*.jsonl')]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def find_transcript(arg: str | None) -> Path:
    """A path, or a session-id prefix (or the latest session) in the current project's transcript folder."""
    if arg and Path(arg).is_file():
        return Path(arg)
    files = project_sessions()
    if arg:
        files = [f for f in files if f.name.startswith(arg)]
    if not files:
        slug = project_slug(Path.cwd())
        raise TokensError(f'no transcript for {arg or "the latest session"} under {PROJECTS} (project slug {slug})')
    return files[0]


def load(path: Path) -> tuple[list[dict[str, Any]], int]:
    """Parsed JSON lines and the number of lines that were not valid JSON objects."""
    entries: list[dict[str, Any]] = []
    bad = 0
    with path.open(encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                continue
            if isinstance(entry, dict):
                entries.append(entry)  # pyright: ignore[reportUnknownArgumentType]
            else:
                bad += 1
    return entries, bad


def requests(entries: list[dict[str, Any]], *, sidechain: bool = False) -> list[dict[str, Any]]:
    """One row per API request, deduplicated by request id; the main conversation unless `sidechain`."""
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for e in entries:
        msg = e.get('message') or {}
        usage = msg.get('usage')
        key = e.get('requestId') or msg.get('id') or ''
        if e.get('type') != 'assistant' or not usage or bool(e.get('isSidechain')) != sidechain or key in seen:
            continue
        seen.add(key)
        rows.append({
            'model': msg.get('model', '?'),
            'fresh': usage.get('input_tokens', 0),
            'write': usage.get('cache_creation_input_tokens', 0),
            'read': usage.get('cache_read_input_tokens', 0),
            'output': usage.get('output_tokens', 0),
        })
    return rows


def main_rows(rows: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """The most common model and the rows that used it."""
    model = Counter(r['model'] for r in rows).most_common(1)[0][0]
    return model, [r for r in rows if r['model'] == model]


def _context(row: dict[str, Any]) -> int:
    return int(row['fresh'] + row['write'] + row['read'])


def _size(content: Any) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(len(b.get('text', '')) if isinstance(b, dict) else len(str(b)) for b in content)  # pyright: ignore[reportUnknownArgumentType, reportUnknownMemberType, reportUnknownVariableType]
    return len(str(content))


def history(entries: list[dict[str, Any]]) -> tuple[Counter[str], list[tuple[int, str, str]]]:
    """Characters of visible history by source, and every tool result as (chars, tool, input preview).

    Transcripts can store the same tool call or result in more than one entry; each id is counted once.
    """
    names: dict[str, tuple[str, str]] = {}
    seen_results: set[str] = set()
    by_source: Counter[str] = Counter()
    results: list[tuple[int, str, str]] = []
    for e in entries:
        if e.get('isSidechain'):
            continue
        content = (e.get('message') or {}).get('content')
        if isinstance(content, str):
            by_source[f'{e.get("type")} text'] += len(content)
            continue
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            kind = b.get('type')
            if kind == 'tool_use':
                if b.get('id', '') in names:
                    continue
                preview = json.dumps(b.get('input', {}))
                names[b.get('id', '')] = (b.get('name', '?'), preview[:PREVIEW_CHARS])
                by_source['tool-call inputs'] += len(preview)
            elif kind == 'tool_result':
                result_id = b.get('tool_use_id', '')
                if result_id in seen_results:
                    continue
                seen_results.add(result_id)
                tool, preview = names.get(result_id, ('?', ''))
                n = _size(b.get('content'))
                by_source[f'{tool} results'] += n
                results.append((n, tool, preview))
            elif kind == 'text':
                by_source[f'{e.get("type")} text'] += len(b.get('text', ''))
            elif kind == 'thinking':
                by_source['thinking (visible part)'] += len(b.get('thinking', ''))
    return by_source, results


def simulate_resets(contexts: list[int], threshold: int, restart: int) -> tuple[int, int]:
    """Input processed if the context went back to `restart` tokens whenever it passed `threshold`."""
    total, resets, cur = 0, 0, contexts[0]
    for i, c in enumerate(contexts):
        if i:
            cur += max(c - contexts[i - 1], 0)
        if cur > threshold:
            cur, resets = restart, resets + 1
        total += cur
    return total, resets


def subagent_files(transcript: Path) -> list[Path]:
    """Subagent transcripts live in `<session-id>/subagents/agent-*.jsonl` next to the session file."""
    return sorted((transcript.with_suffix('') / 'subagents').glob('agent-*.jsonl'))


def _session_summary(path: Path) -> str:
    entries, _ = load(path)
    rows = requests(entries)
    when = datetime.fromtimestamp(path.stat().st_mtime).strftime('%Y-%m-%d %H:%M')
    if not rows:
        return f'{path.name[:8]}  {when}  {0:4} requests'
    _, rows = main_rows(rows)
    return f'{path.name[:8]}  {when}  {len(rows):4} requests  max context {max(_context(r) for r in rows):,}'


def render_list() -> str:
    files = project_sessions()[:LIST_LIMIT]
    if not files:
        raise TokensError(f'no sessions under {PROJECTS} (project slug {project_slug(Path.cwd())})')
    return '\n'.join(_session_summary(f) for f in files)


def render_tokens(path: Path, *, top: int = 8, restart: int = 27_500, thresholds: str = '100000,150000,200000') -> str:
    try:
        limits = [int(x) for x in thresholds.split(',')]
    except ValueError as exc:
        raise TokensError(f'--thresholds must be comma-separated integers, got {thresholds!r}') from exc
    entries, bad = load(path)
    rows = requests(entries)
    if not rows:
        raise TokensError(f'{path.name}: no API requests with usage')
    model, rows = main_rows(rows)
    contexts = [_context(r) for r in rows]
    processed = sum(contexts)
    out: list[str] = []
    out.append(f'{path.name}: {len(rows)} requests on {model}' + (f' ({bad} unreadable lines skipped)' if bad else ''))
    out.append(f'input processed {processed:,}: fresh {sum(r["fresh"] for r in rows):,}, cache write {sum(r["write"] for r in rows):,}, '
               f'cache read {sum(r["read"] for r in rows):,}; output {sum(r["output"] for r in rows):,}')
    out.append(f'context per request: first {contexts[0]:,}, median {int(statistics.median(contexts)):,}, max {max(contexts):,}')
    out.append(f'first request\'s context x requests = {100 * contexts[0] * len(rows) / processed:.0f}% of input processed (upper bound for fixed overhead)')

    sub: list[dict[str, Any]] = []
    sub_bad = 0
    for f in subagent_files(path):
        sub_entries, n_bad = load(f)
        sub += requests(sub_entries, sidechain=True)
        sub_bad += n_bad
    if sub:
        sub_processed = sum(_context(r) for r in sub)
        out.append(f'subagents: {len(sub)} requests, {sub_processed:,} input processed; main + subagents = {processed + sub_processed:,}'
                   + (f' ({sub_bad} unreadable lines skipped)' if sub_bad else ''))

    by_source, results = history(entries)
    total = sum(by_source.values())
    out.append(f'\nvisible history: {total:,} chars (~{total // 4:,}-{total * 10 // 32:,} tokens); thinking is mostly not stored as text')
    for source, n in by_source.most_common(SOURCE_LIMIT):
        out.append(f'  {n:9,}  {100 * n / total:5.1f}%  {source}')
    out.append('largest tool results:')
    for n, tool, preview in sorted(results, reverse=True)[:top]:
        out.append(f'  {n:9,}  {tool:12} {preview}')

    out.append(f'\nreset simulation (estimate: assumes the same work continues after /clear + handoff at {restart:,} tokens):')
    for t in limits:
        sim, resets = simulate_resets(contexts, t, restart)
        out.append(f'  above {t:,}: {resets} resets, {sim:,} processed ({100 * (1 - sim / processed):.0f}% less)')
    return '\n'.join(out)


def tokens(
    session: Annotated[str | None, 'Transcript path or session-id prefix (default: latest session of this project)'] = None,
    /,
    list: Annotated[bool, 'List the 10 most recent sessions of this project instead of a report'] = False,
    top: Annotated[int, 'Largest tool results to list'] = 8,
    restart: Annotated[int, 'Context after /clear + handoff, in tokens'] = 27_500,
    thresholds: Annotated[str, 'Comma-separated reset thresholds for the simulation'] = '100000,150000,200000',
) -> None:
    """Show where a Claude Code session's tokens went."""
    if list:
        print(render_list())
    else:
        print(render_tokens(find_transcript(session), top=top, restart=restart, thresholds=thresholds))
