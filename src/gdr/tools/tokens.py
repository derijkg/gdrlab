"""Show where a Claude Code session's tokens went: requests, context per request, history by source, reset simulation."""
from __future__ import annotations

import json
import os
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
WIDTH = 100  # report lines stay within this many characters (the first line holds the title and may not)
LABEL = 17  # width of the report's label column
PREVIEW_CHARS = 200  # a tool call's preview as history() keeps it; trimmed to fit WIDTH when printed
CHARS_PER_TOKEN = 3.5  # rough average for code and English, used only for the thinking estimate
_CD = re.compile(r'''^cd\s+("[^"]*"|'[^']*'|[^\s;&]+)\s*(?:&&|;)\s*''')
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


def _fit(text: str, width: int) -> str:
    return text if len(text) <= width else text[:max(width - 3, 0)] + '...'


def _plural(n: int, word: str) -> str:
    return f'{n:,} {word}' + ('' if n == 1 else 's')


def _same_dir(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _short_path(path: str, root: str | None) -> str:
    """`path` relative to the session's directory, else to the home folder (as ~/), with forward slashes."""
    p = Path(path)
    for base, prefix in ((root, ''), (str(Path.home()), '~/')):
        if base:
            try:
                return prefix + p.relative_to(base).as_posix()
            except ValueError:
                continue
    return p.as_posix()


def preview(tool_input: Any, root: str | None = None) -> str:
    """One readable line for a tool call: its file, command (without `cd <root> &&`), pattern, URL or query, else JSON."""
    inp: dict[str, Any] = tool_input if isinstance(tool_input, dict) else {}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(path := inp.get('file_path') or inp.get('notebook_path'), str):
        text = _short_path(path, root)
    elif isinstance(command := inp.get('command'), str):
        text = command.strip()
        if root and (m := _CD.match(text)) and _same_dir(m.group(1).strip('"\''), root):
            text = text[m.end():]
    elif isinstance(pattern := inp.get('pattern'), str):
        where = inp.get('path')
        text = pattern + (f' in {_short_path(where, root)}' if isinstance(where, str) else '')
    else:
        text = next((v for k in ('url', 'query', 'description', 'skill') if isinstance(v := inp.get(k), str)),
                    json.dumps(tool_input))
    return _fit(' '.join(text.split()), PREVIEW_CHARS)


def history(entries: list[dict[str, Any]]) -> tuple[Counter[str], list[tuple[int, str, str]]]:
    """Characters of the user and assistant messages by source, and every tool result as (chars, tool, input preview).

    Other entries (attachments, request records) mix internal state with copies of content and are left out.
    Transcripts can store the same tool call or result in more than one entry; each id is counted once.
    """
    names: dict[str, tuple[str, str]] = {}
    seen_results: set[str] = set()
    by_source: Counter[str] = Counter()
    results: list[tuple[int, str, str]] = []
    root = next((e['cwd'] for e in entries if isinstance(e.get('cwd'), str)), None)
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
                names[b.get('id', '')] = (b.get('name', '?'), preview(b.get('input', {}), root))
                by_source['tool-call inputs'] += len(json.dumps(b.get('input', {})))
            elif kind == 'tool_result':
                result_id = b.get('tool_use_id', '')
                if result_id in seen_results:
                    continue
                seen_results.add(result_id)
                tool, text = names.get(result_id, ('?', ''))
                n = _size(b.get('content'))
                by_source[f'{tool} results'] += n
                results.append((n, tool, text))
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


def thinking_tokens(output: int, visible_chars: int) -> int:
    """Thinking tokens, estimated: transcripts keep little thinking text, but output tokens include all of it.

    Thinking also stays in the context of later requests (measured: context growth matches output plus tool results).
    """
    return max(round(output - visible_chars / CHARS_PER_TOKEN), 0)


def _labelled(label: str, *lines: str) -> list[str]:
    """Report lines in the label column: the label on the first line, blank on the rest."""
    return [(label if i == 0 else '').ljust(LABEL) + line for i, line in enumerate(lines)]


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
    totals = {k: sum(r[k] for r in rows) for k in ('fresh', 'write', 'read', 'output')}
    spent = sum(cost(r) for r in rows)
    w = WEIGHTS
    parts = {'output': totals['output'] * w['output'], 'cache reads': totals['read'] * w['read'],
             'fresh input': totals['fresh'] * w['fresh']}
    parts['cache writes'] = spent - sum(parts.values())
    shares = ', '.join(f'{k} {100 * v / spent:.0f}%' for k, v in sorted(parts.items(), key=lambda kv: -kv[1]))
    usd = recorded_cost(entries)
    out = [f'{path.stem}  {t}' if (t := title(entries)) else path.stem,
           f'{_plural(len(rows), "request")} on {model}' + (f' ({bad} unreadable lines skipped)' if bad else ''), '']
    out += _labelled('input processed', f'{processed:,}: cache read {totals["read"]:,}, cache write {totals["write"]:,}, '
                                        f'fresh {totals["fresh"]:,}')
    by_source, results = history(entries)
    visible = by_source['assistant text'] + by_source['tool-call inputs'] + by_source['thinking (visible part)']
    out += _labelled('output', f'{totals["output"]:,}, of which thinking ~{thinking_tokens(totals["output"], visible):,} '
                               '(estimated: output minus visible output)')
    out += _labelled('cost', f'{spent:,.0f} units (1 unit = one uncached input token)', shares,
                     *([f'Claude Code recorded ${usd:.2f} for the session (all models)'] if usd is not None else []))
    out += _labelled('context', f'first {contexts[0]:,}, median {int(statistics.median(contexts)):,}, max {max(contexts):,}',
                     f'fixed overhead at most {100 * contexts[0] * len(rows) / processed:.0f}% of input processed '
                     '(first context x requests)')

    sub: list[dict[str, Any]] = []
    sub_bad = 0
    for f in subagent_files(path):
        sub_entries, n_bad = load(f)
        sub += requests(sub_entries, sidechain=True)
        sub_bad += n_bad
    if sub:
        sub_processed = sum(_context(r) for r in sub)
        out += _labelled('subagents', f'{_plural(len(sub), "request")}, {sub_processed:,} input processed; '
                                      f'with the main conversation {processed + sub_processed:,}',
                         *([f'{sub_bad} unreadable lines skipped'] if sub_bad else []))

    chars = sum(by_source.values())
    out += ['', *_labelled('visible history', f'{chars:,} chars in user and assistant messages, '
                                              f'~{chars // 4:,}-{chars * 10 // 32:,} tokens',
                           'thinking is mostly not stored as text')]
    out += [f'  {n:9,}  {100 * n / chars:5.1f}%  {source}' for source, n in by_source.most_common(SOURCE_LIMIT)]
    if biggest := sorted(results, reverse=True)[:top]:
        tool_w = min(max(len(tool) for _, tool, _ in biggest), 20)
        room = WIDTH - (2 + 9 + 2 + tool_w + 2)
        out += ['', 'largest tool results']
        out += [f'  {n:9,}  {_fit(tool, tool_w):{tool_w}}  {_fit(text, room)}'.rstrip() for n, tool, text in biggest]

    growth = sum(max(b - a, 0) for a, b in pairwise(contexts)) / max(len(contexts) - 1, 1)
    base = (spent - totals['read'] * w['read']) / len(rows)
    per_request = {t: steady_state(growth, base, t, restart, handoff_output) for t in limits}
    cheapest = min((v for v in per_request.values() if v is not None), default=None)
    row = '  {:>11}  {:>6}  {:>15}  {:>6}  {:>11}  {:>6}  {:>8}'
    out += ['', 'reset simulation (estimate: the same work continues after each /clear)']
    out += _labelled('each reset', f'handoff: {HANDOFF_REQUESTS} requests at the threshold, {HANDOFF_WRITES:,} cache writes, '
                                   f'{handoff_output:,} output',
                     f'resume: {RESUME_REQUESTS} requests, {RESUME_WRITES:,} cache writes, {RESUME_OUTPUT:,} output; '
                     f'work resumes at {restart:,}')
    out.append(row.format('threshold', 'resets', 'input processed', 'change', 'cost', 'change', 'long run'))
    out.append(row.format('none', 0, f'{processed:,}', '', f'{spent:,.0f}', '', '').rstrip())
    for t in limits:
        sim, sim_cost, resets = simulate_resets(rows, t, restart, handoff_output)
        v = per_request[t]
        long_run = 'n/a' if v is None or cheapest is None else f'{100 * (v / cheapest - 1):+.0f}%'
        out.append(row.format(f'{t:,}', resets, f'{sim:,}', f'{100 * (sim / processed - 1):+.0f}%', f'{sim_cost:,.0f}',
                              f'{100 * (sim_cost / spent - 1):+.0f}%', long_run))
    out += _labelled('long run', f'cost per request vs the best threshold, if work goes on growing {growth:,.0f} per request')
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
