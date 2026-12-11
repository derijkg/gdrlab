"""Show where a Claude Code session's tokens went: requests, context per request, history by source, reset simulation."""
from __future__ import annotations

import json
import re
import statistics
from collections import Counter
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Any

PROJECTS = Path.home() / '.claude' / 'projects'
LIST_LIMIT = 10
SOURCE_LIMIT = 10
PREVIEW_CHARS = 90
# Price per token relative to an uncached input token: Opus 5.5, fitted exactly from Claude Code's own cost records
# (`cost-state` entries; scripts/fit_prices.py). Haiku 5.5 shows the same output ratio.
WEIGHTS = {'fresh': 1.0, 'write_5m': 1.25, 'write_1h': 2.0, 'read': 0.05, 'output': 5.0}
# One reset, measured once on gdr sessions (2026-12-11): writing the handoff took 3 requests at the threshold context,
# 22k output at max effort and about 30k cache writes (d88f1cc7); after /clear, 4 requests re-wrote 30k tokens to the
# cache (instructions, handoff, files read again) with 2k output, and work resumed at about 50k of context (e5536a83).
HANDOFF_REQUESTS = 3
HANDOFF_WRITES = 30_000
RESUME_REQUESTS = 4
RESUME_WRITES = 30_000
RESUME_OUTPUT = 2_000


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
        write = usage.get('cache_creation_input_tokens', 0)
        rows.append({
            'model': msg.get('model', '?'),
            'fresh': usage.get('input_tokens', 0),
            'write': write,
            'write_1h': min((usage.get('cache_creation') or {}).get('ephemeral_1h_input_tokens', 0), write),
            'read': usage.get('cache_read_input_tokens', 0),
            'output': usage.get('output_tokens', 0),
        })
    return rows


def _new_cost(row: dict[str, Any]) -> float:
    w = WEIGHTS
    return row['fresh'] * w['fresh'] + (row['write'] - row['write_1h']) * w['write_5m'] + row['write_1h'] * w['write_1h']


def cost(row: dict[str, Any]) -> float:
    """A request's price in uncached-input-token units (WEIGHTS); cache writes without a 1-hour split count as 5-minute."""
    return _new_cost(row) + row['read'] * WEIGHTS['read'] + row['output'] * WEIGHTS['output']


def recorded_cost(entries: list[dict[str, Any]]) -> float | None:
    """The session's cost in USD as Claude Code recorded it (the last `cost-state` entry), all models; None if absent."""
    for e in reversed(entries):
        if e.get('type') == 'cost-state' and isinstance(e.get('totalCostUSD'), (int, float)):
            return float(e['totalCostUSD'])
    return None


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
    """Characters of the user and assistant messages by source, and every tool result as (chars, tool, input preview).

    Other entries (attachments, request records) mix internal state with copies of content and are left out.
    Transcripts can store the same tool call or result in more than one entry; each id is counted once.
    """
    names: dict[str, tuple[str, str]] = {}
    seen_results: set[str] = set()
    by_source: Counter[str] = Counter()
    results: list[tuple[int, str, str]] = []
    for e in entries:
        if e.get('isSidechain') or e.get('type') not in ('user', 'assistant'):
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


def reset_cost(context: int, restart: int, handoff_output: int) -> tuple[int, float]:
    """Input processed and cost of one reset at `context`: writing the handoff, then resuming after /clear."""
    w = WEIGHTS
    processed = HANDOFF_REQUESTS * context + RESUME_REQUESTS * restart
    return processed, (processed * w['read'] + (HANDOFF_WRITES + RESUME_WRITES) * w['write_1h']
                       + (handoff_output + RESUME_OUTPUT) * w['output'])


def simulate_resets(rows: list[dict[str, Any]], threshold: int, restart: int, handoff_output: int) -> tuple[int, float, int]:
    """Input processed, cost and resets if the context went back to `restart` whenever it passed `threshold`.

    The same work continues after each reset: a request keeps its output and its newly cached tokens (capped at the
    simulated context), and only the history it reads from the cache shrinks. The simulated context grows as the real
    one does and never exceeds it, so a real drop (compaction) carries over. Each reset adds `reset_cost`.
    """
    processed, total, resets = 0, 0.0, 0
    cur = prev = _context(rows[0])
    for i, row in enumerate(rows):
        c = _context(row)
        if i:
            cur = min(cur + max(c - prev, 0), c)
        prev = c
        if cur > threshold:
            p, extra = reset_cost(cur, restart, handoff_output)
            processed, total, resets, cur = processed + p, total + extra, resets + 1, restart
        new = row['fresh'] + row['write']
        kept = min(new, cur)
        processed += cur
        total += ((_new_cost(row) * kept / new) if new else 0.0) + (cur - kept) * WEIGHTS['read'] + row['output'] * WEIGHTS['output']
    return processed, total, resets


def steady_state(growth: float, base: float, threshold: int, restart: int, handoff_output: int) -> float | None:
    """Average cost per request in continuous work that resets at `threshold`, None if it is not above `restart`.

    `growth` is the context added per request and `base` the cost per request apart from cache reads; the context
    climbs from `restart` to `threshold`, and each cycle pays one `reset_cost`.
    """
    if threshold <= restart or growth <= 0:
        return None
    _, per_reset = reset_cost(threshold, restart, handoff_output)
    return base + WEIGHTS['read'] * (restart + threshold) / 2 + per_reset * growth / (threshold - restart)


def subagent_files(transcript: Path) -> list[Path]:
    """Subagent transcripts live in `<session-id>/subagents/agent-*.jsonl` next to the session file."""
    return sorted((transcript.with_suffix('') / 'subagents').glob('agent-*.jsonl'))


def title(entries: list[dict[str, Any]]) -> str:
    """The session's latest generated title (the last `ai-title` entry's `aiTitle`), or '' if there is none."""
    for e in reversed(entries):
        if e.get('type') == 'ai-title' and isinstance(e.get('aiTitle'), str):
            return e['aiTitle']
    return ''


def _session_summary(path: Path) -> str:
    entries, _ = load(path)
    rows = requests(entries)
    when = datetime.fromtimestamp(path.stat().st_mtime).strftime('%Y-%m-%d %H:%M')
    peak = ' ' * 19
    if rows:
        _, rows = main_rows(rows)
        peak = f'max context {max(_context(r) for r in rows):7,}'
    return f'{path.name[:8]}  {when}  {len(rows):4} requests  {peak}  {title(entries)}'.rstrip()


def render_list() -> str:
    files = project_sessions()[:LIST_LIMIT]
    if not files:
        raise TokensError(f'no sessions under {PROJECTS} (project slug {project_slug(Path.cwd())})')
    return '\n'.join(_session_summary(f) for f in files)


def render_tokens(path: Path, *, top: int = 8, restart: int = 50_000, handoff_output: int = 22_000,
                  thresholds: str = '100000,150000,200000,300000') -> str:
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
    name = f'{path.name} "{t}"' if (t := title(entries)) else path.name
    out.append(f'{name}: {len(rows)} requests on {model}' + (f' ({bad} unreadable lines skipped)' if bad else ''))
    out.append(f'input processed {processed:,}: fresh {sum(r["fresh"] for r in rows):,}, cache write {sum(r["write"] for r in rows):,}, '
               f'cache read {sum(r["read"] for r in rows):,}; output {sum(r["output"] for r in rows):,}')
    spent = sum(cost(r) for r in rows)
    w = WEIGHTS
    parts = {'output': sum(r['output'] for r in rows) * w['output'], 'cache reads': sum(r['read'] for r in rows) * w['read'],
             'fresh input': sum(r['fresh'] for r in rows) * w['fresh']}
    parts['cache writes'] = spent - sum(parts.values())
    shares = ', '.join(f'{k} {100 * v / spent:.0f}%' for k, v in sorted(parts.items(), key=lambda kv: -kv[1]))
    usd = recorded_cost(entries)
    out.append(f'cost {spent:,.0f} units (1 = one uncached input token): {shares}'
               + (f'; Claude Code recorded ${usd:.2f} for the session (all models)' if usd is not None else ''))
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
    out.append(f'\nvisible history (user and assistant messages): {total:,} chars (~{total // 4:,}-{total * 10 // 32:,} tokens); thinking is mostly not stored as text')
    for source, n in by_source.most_common(SOURCE_LIMIT):
        out.append(f'  {n:9,}  {100 * n / total:5.1f}%  {source}')
    out.append('largest tool results:')
    for n, tool, preview in sorted(results, reverse=True)[:top]:
        out.append(f'  {n:9,}  {tool:12} {preview}')

    out.append('\nreset simulation (estimate: the same work continues after each /clear). Each reset adds:')
    out.append(f'  handoff {HANDOFF_REQUESTS} requests at the threshold, {HANDOFF_WRITES:,} cache writes, {handoff_output:,} output; '
               f'resume {RESUME_REQUESTS} requests, {RESUME_WRITES:,} cache writes, {RESUME_OUTPUT:,} output, work resumes at {restart:,}')
    out.append(f'  {"no resets":15}            processed {processed:12,}         cost {spent:12,.0f}')
    for t in limits:
        sim, sim_cost, resets = simulate_resets(rows, t, restart, handoff_output)
        out.append(f'  {f"above {t:,}":15} {resets:3} resets  processed {sim:12,} ({100 * (sim / processed - 1):+4.0f}%)  '
                   f'cost {sim_cost:12,.0f} ({100 * (sim_cost / spent - 1):+4.0f}%)')
    growth = sum(max(b - a, 0) for a, b in pairwise(contexts)) / max(len(contexts) - 1, 1)
    base = (spent - sum(r['read'] for r in rows) * w['read']) / len(rows)
    per_request = {t: steady_state(growth, base, t, restart, handoff_output) for t in limits}
    if valid := [v for v in per_request.values() if v is not None]:
        cells = ', '.join(f'{t:,} ' + ('n/a' if v is None else f'{100 * (v / min(valid) - 1):+.0f}%') for t, v in per_request.items())
        out.append(f'  continuous work growing {growth:,.0f} per request, cost per request against the best threshold: {cells}')
    return '\n'.join(out)


def tokens(
    session: Annotated[str | None, 'Transcript path or session-id prefix (default: latest session of this project)'] = None,
    /,
    list: Annotated[bool, 'List the 10 most recent sessions of this project instead of a report'] = False,
    top: Annotated[int, 'Largest tool results to list'] = 8,
    restart: Annotated[int, 'Context when work resumes after /clear (handoff and files read again), in tokens'] = 50_000,
    handoff_output: Annotated[int, 'Output tokens spent writing one handoff (thinking included)'] = 22_000,
    thresholds: Annotated[str, 'Comma-separated reset thresholds for the simulation'] = '100000,150000,200000,300000',
) -> None:
    """Show where a Claude Code session's tokens went."""
    if list:
        print(render_list())
    else:
        print(render_tokens(find_transcript(session), top=top, restart=restart, handoff_output=handoff_output,
                            thresholds=thresholds))
