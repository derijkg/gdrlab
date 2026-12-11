"""Anatomy of a session: what fills the context (hidden thinking, tool I/O, dialog), cache re-writes, unrecorded requests."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

from gdr.tools.tokens import WEIGHTS, find_transcript, load, subagent_files

CHARS_PER_TOKEN = 3.5  # rough average for code and English; every split below is an estimate because of it
REWRITE_SHARE = 0.5  # a request whose cache write is over half its context rebuilt the cache
USAGE_KEYS = {'fresh': 'input_tokens', 'write': 'cache_creation_input_tokens', 'read': 'cache_read_input_tokens',
              'output': 'output_tokens'}
RECORD_KEYS = {'fresh': 'inputTokens', 'write': 'cacheCreationInputTokens', 'read': 'cacheReadInputTokens',
               'output': 'outputTokens'}


def usage_rows(entries: list[dict[str, Any]], *, main_only: bool = True) -> list[dict[str, Any]]:
    """Requests in order (one per request id) with token counts, time, model, effort and visible blocks."""
    rows: dict[str, dict[str, Any]] = {}
    for e in entries:
        msg = e.get('message') or {}
        if e.get('type') != 'assistant' or (main_only and e.get('isSidechain')):
            continue
        rid = e.get('requestId') or msg.get('id') or ''
        row = rows.setdefault(rid, {'blocks': [], 'time': e.get('timestamp'), 'model': msg.get('model', '?'),
                                    'effort': e.get('effort'), 'usage': {}})
        if msg.get('usage'):
            row['usage'] = msg['usage']
        row['blocks'] += [b for b in msg.get('content') or [] if isinstance(b, dict)]
    out = [r for r in rows.values() if r['usage']]
    for r in out:
        r.update({k: int(r['usage'].get(v, 0) or 0) for k, v in USAGE_KEYS.items()})
        r['context'] = r['fresh'] + r['write'] + r['read']
        r['write_1h'] = min(int((r['usage'].get('cache_creation') or {}).get('ephemeral_1h_input_tokens', 0) or 0), r['write'])
    return out


def visible_chars(entries: list[dict[str, Any]]) -> Counter[str]:
    """Characters by kind in the main conversation; each tool call and result id counted once."""
    seen: set[tuple[str, str]] = set()
    chars: Counter[str] = Counter()
    for e in entries:
        if e.get('isSidechain') or e.get('type') not in ('user', 'assistant'):
            continue
        who = 'assistant text' if e.get('type') == 'assistant' else 'user text'
        content = (e.get('message') or {}).get('content')
        if isinstance(content, str):
            chars[who] += len(content)
            continue
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            kind, key = str(b.get('type')), str(b.get('id') or b.get('tool_use_id') or '')
            if key and (kind, key) in seen:
                continue
            if key:
                seen.add((kind, key))
            if kind == 'text':
                chars[who] += len(b.get('text', ''))
            elif kind == 'thinking':
                chars['thinking shown'] += len(b.get('thinking', ''))
            elif kind == 'tool_use':
                chars['tool inputs'] += len(json.dumps(b.get('input', {})))
            elif kind == 'tool_result':
                c = b.get('content')
                chars['tool results'] += len(c) if isinstance(c, str) else sum(
                    len(x.get('text', '')) for x in c or [] if isinstance(x, dict))
    return chars


def units(r: dict[str, Any]) -> float:
    """A request's price in uncached-input-token units of the main model (gdr tokens WEIGHTS)."""
    w = WEIGHTS
    return (r['fresh'] * w['fresh'] + (r['write'] - r['write_1h']) * w['write_5m'] + r['write_1h'] * w['write_1h']
            + r['read'] * w['read'] + r['output'] * w['output'])


def _minutes(a: str | None, b: str | None) -> str:
    return f'{(datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60:,.0f} min' if a and b else '?'


def report(path: Path, tail: int) -> list[str]:
    entries, _ = load(path)
    rows = usage_rows(entries)
    if not rows:
        return [f'{path.stem[:8]}: no requests with usage']
    model = Counter(r['model'] for r in rows).most_common(1)[0][0]
    total = sum(units(r) for r in rows)
    ctx = [r['context'] for r in rows]
    out = [(f'{path.stem[:8]}  {len(rows)} main requests on {model}, effort {dict(Counter(r["effort"] for r in rows))}, '
            f'{total:,.0f} units')]

    # 1. What the context grew by. Thinking bills as output and stays in context, but is mostly not stored as text.
    chars = visible_chars(entries)
    output = sum(r['output'] for r in rows)
    shown = (chars['assistant text'] + chars['tool inputs'] + chars['thinking shown']) / CHARS_PER_TOKEN
    hidden = max(output - shown, 0)
    growth = sum(max(b - a, 0) for a, b in pairwise(ctx))
    parts = {'hidden thinking': hidden, 'tool results': chars['tool results'] / CHARS_PER_TOKEN,
             'tool inputs': chars['tool inputs'] / CHARS_PER_TOKEN,
             'dialog (user and assistant text, shown thinking)': (
                 (chars['user text'] + chars['assistant text'] + chars['thinking shown']) / CHARS_PER_TOKEN)}
    parts['other (hook output, reminders: the remainder)'] = max(growth - sum(parts.values()), 0)
    out.append(f'  context growth {growth:,} tokens (sum of increases), split estimated at {CHARS_PER_TOKEN} chars/token:')
    out += [f'    {v:9,.0f}  {100 * v / max(growth, 1):3.0f}%  {k}' for k, v in parts.items()]
    out.append(f'  output {output:,}, of which hidden thinking ~{hidden:,.0f}: '
               f'{100 * hidden * WEIGHTS["output"] / total:.0f}% of the cost as output alone')

    # Thinking stays in context: it is also written to the cache once and re-read by every later request.
    write_tokens = sum(r['write'] for r in rows)
    write_rate = sum((r['write'] - r['write_1h']) * WEIGHTS['write_5m'] + r['write_1h'] * WEIGHTS['write_1h']
                     for r in rows) / max(write_tokens, 1)
    carried = re_read = 0.0
    for i, r in enumerate(rows):
        if i and r['context'] < 0.8 * rows[i - 1]['context']:
            carried = 0.0  # compaction dropped the earlier thinking
        re_read += carried * WEIGHTS['read']
        seen_chars = sum(len(b.get('text', '')) if b.get('type') == 'text' else len(b.get('thinking', ''))
                         if b.get('type') == 'thinking' else len(json.dumps(b.get('input', {})))
                         if b.get('type') == 'tool_use' else 0 for b in r['blocks'])
        carried += max(r['output'] - seen_chars / CHARS_PER_TOKEN, 0)
    driven = hidden * (WEIGHTS['output'] + write_rate) + re_read
    out.append(f'  thinking-driven cost (output, cache write, re-reads by later requests): ~{100 * driven / total:.0f}% '
               f'(output {100 * hidden * WEIGHTS["output"] / total:.0f}, write {100 * hidden * write_rate / total:.0f}, '
               f're-read {100 * re_read / total:.0f})')

    # 2. Cache re-writes: a large write mid-session means the cache was rebuilt (idle expiry, compaction, model switch).
    out.append('  cache re-writes (write over half the context), extra cost against reading the same tokens:')
    found = 0
    for prev, r in pairwise(rows):
        if r['context'] > 20_000 and r['write'] > REWRITE_SHARE * r['context']:
            found += 1
            rate = WEIGHTS['write_1h'] if r['write_1h'] else WEIGHTS['write_5m']
            extra = r['write'] * (rate - WEIGHTS['read'])
            why = ('model switch' if r['model'] != prev['model'] else
                   'context dropped (compaction)' if r['context'] < 0.8 * prev['context'] else 'cache expired or prefix changed')
            out.append(f'    after {_minutes(prev["time"], r["time"])}: {r["write"]:,} written at {r["context"]:,} context, '
                       f'+{extra:,.0f} units ({100 * extra / total:.1f}%), {why}')
    if not found:
        out.append('    none')

    # 3. Requests in Claude Code's cost record but in no transcript: compaction, titles, suggestions, recaps.
    states = [e for e in entries if e.get('type') == 'cost-state']
    if states:
        logged: dict[str, Counter[str]] = {}
        for f in [path, *subagent_files(path)]:
            for r in usage_rows(load(f)[0], main_only=False):
                logged.setdefault(r['model'], Counter()).update({k: r[k] for k in USAGE_KEYS})
        out.append(f'  cost record ${states[-1].get("totalCostUSD", 0):.2f}; tokens it has that no transcript request has:')
        for m, u in (states[-1].get('modelUsage') or {}).items():
            missing = {k: int(u.get(v, 0) or 0) - logged.get(m, Counter())[k] for k, v in RECORD_KEYS.items()}
            out.append(f'    {m} (${float(u.get("costUSD", 0) or 0):.2f}): ' + ', '.join(f'{k} {v:,}' for k, v in missing.items()))

    # 4. The last requests: output tokens and the visible blocks that produced them.
    if tail:
        out.append(f'  last {tail} requests (context, output: visible blocks):')
        for r in rows[-tail:]:
            blocks = [f"{b.get('name')} {len(json.dumps(b.get('input', {}))):,} ch" if b.get('type') == 'tool_use'
                      else f"text {len(b.get('text', '')):,} ch" for b in r['blocks'] if b.get('type') in ('tool_use', 'text')]
            out.append(f'    {r["context"] // 1000}k, {r["output"]:,}: ' + ', '.join(dict.fromkeys(blocks)))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sessions', nargs='+', help='transcript paths or session-id prefixes of this project')
    parser.add_argument('--tail', type=int, default=0, help='also list the last N requests')
    args = parser.parse_args()
    for s in args.sessions:
        print('\n'.join(report(find_transcript(s), args.tail)))


if __name__ == '__main__':
    main()
