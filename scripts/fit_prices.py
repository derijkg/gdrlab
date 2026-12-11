"""Fit each model's USD price per token from Claude Code's cost records (`cost-state` entries in session transcripts)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

COLUMNS = ['input', 'output', 'cache_read', 'write_5m', 'write_1h', 'web_search']


def points(root: Path) -> dict[str, set[tuple[float, ...]]]:
    """Distinct (usage..., costUSD) rows per model; the records are cumulative per session."""
    found: dict[str, set[tuple[float, ...]]] = {}
    for f in root.glob('**/*.jsonl'):
        with f.open(encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if '"cost-state"' not in line:
                    continue
                entry = json.loads(line)
                for model, u in (entry.get('modelUsage') or {}).items():
                    found.setdefault(model, set()).add((
                        u['inputTokens'], u['outputTokens'], u['cacheReadInputTokens'],
                        u.get('cacheCreationEphemeral5mInputTokens', 0), u.get('cacheCreationEphemeral1hInputTokens', 0),
                        u.get('webSearchRequests', 0), u['costUSD']))
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', nargs='?', default=Path.home() / '.claude' / 'projects', type=Path)
    args = parser.parse_args()
    for model, rows in sorted(points(args.root).items()):
        a = np.array(sorted(rows), dtype=float)
        x, y = a[:, :-1], a[:, -1]
        used = x.any(axis=0)
        if len(a) < 2 * used.sum():
            print(f'{model}: {len(a)} records, too few to fit {used.sum()} prices')
            continue
        coef, *_ = np.linalg.lstsq(x[:, used], y, rcond=None)
        worst = float(np.abs(y - x[:, used] @ coef).max())
        prices = {c: p * 1e6 for c, p in zip([c for c, u in zip(COLUMNS, used) if u], coef)}
        base = prices.get('input')
        cells = ', '.join(f'web_search ${p / 1e6:.3g} each' if c == 'web_search' else
                          f'{c} ${p:.4g}/M' + (f' ({p / base:.3g}x)' if base else '') for c, p in prices.items())
        print(f'{model}: {len(a)} records, largest residual ${worst:.1e}; {cells}')


if __name__ == '__main__':
    main()
