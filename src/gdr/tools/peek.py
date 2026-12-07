"""Token-cheap inspection of data files, notebooks, logs and directories.

Designed for coding agents: bounded output, no full loads unless asked (``--stats``).
"""
from __future__ import annotations

import csv
import io
import json
import sys
from collections import deque
from pathlib import Path
from typing import Annotated, Any

CELL_WIDTH = 40
LINE_WIDTH = 300
SNIFF_BYTES = 8192
EXACT_COUNT_LIMIT = 256 * 1024 * 1024
JSON_LOAD_LIMIT = 50 * 1024 * 1024
DIR_ENTRY_LIMIT = 40
SKELETON_KEYS = 25

TABLE_TEXT_EXT = frozenset({'.csv', '.tsv', '.tab'})
JSONL_EXT = frozenset({'.jsonl', '.ndjson'})
ARROW_EXT = frozenset({'.feather', '.arrow', '.ipc'})
PARQUET_EXT = frozenset({'.parquet', '.pq'})
UNSAFE_EXT = frozenset({'.pkl', '.pickle', '.joblib', '.pt', '.pth', '.ckpt'})


class PeekError(ValueError):
    pass


def _fmt_size(n: int) -> str:
    size = float(n)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if size < 1024 or unit == 'GB':
            return f'{size:.0f} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= 1024
    return f'{size:.1f} GB'


def _trunc(value: Any, width: int = CELL_WIDTH) -> str:
    text = str(value).replace('\r', '').replace('\n', '\\n').replace('\t', '\\t')
    return text if len(text) <= width else text[: width - 3] + '...'


def _render_table(header: list[str], rows: list[list[Any]], max_cols: int) -> list[str]:
    shown = header[:max_cols]
    out = [' | '.join(_trunc(h) for h in shown)]
    out.append('-' * min(len(out[0]), 120))
    for row in rows:
        cells = [_trunc('' if v is None else v) for v in row[:max_cols]]
        out.append(' | '.join(cells))
    if len(header) > max_cols:
        out.append(f'(+{len(header) - max_cols} more columns: {", ".join(header[max_cols:max_cols + 15])}{" ..." if len(header) > max_cols + 15 else ""})')
    return out


def _count_lines(path: Path) -> tuple[int, bool]:
    """Return (line_count, exact). Estimates from the first 8 MB for very large files."""
    size = path.stat().st_size
    with path.open('rb') as fh:
        if size > EXACT_COUNT_LIMIT:
            chunk = fh.read(8 * 1024 * 1024)
            per_byte = chunk.count(b'\n') / max(len(chunk), 1)
            return int(per_byte * size), False
        count = 0
        last = b''
        while block := fh.read(1024 * 1024):
            count += block.count(b'\n')
            last = block
    if last and not last.endswith(b'\n'):
        count += 1
    return count, True


def _is_binary(path: Path) -> bool:
    with path.open('rb') as fh:
        return b'\x00' in fh.read(SNIFF_BYTES)


def _header_line(path: Path, kind: str, extra: str = '') -> str:
    return f'{path.name}  [{kind}]  {_fmt_size(path.stat().st_size)}' + (f'  {extra}' if extra else '')


def _peek_dir(path: Path) -> list[str]:
    entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    by_ext: dict[str, int] = {}
    lines = [f'{path.name}/  [dir]  {len(entries)} entries']
    for entry in entries:
        if entry.is_file():
            by_ext[entry.suffix.lower() or '(none)'] = by_ext.get(entry.suffix.lower() or '(none)', 0) + 1
    if by_ext:
        lines.append('files by ext: ' + ', '.join(f'{k}={v}' for k, v in sorted(by_ext.items(), key=lambda kv: -kv[1])))
    for entry in entries[:DIR_ENTRY_LIMIT]:
        if entry.is_dir():
            lines.append(f'  {entry.name}/')
        else:
            lines.append(f'  {entry.name}  {_fmt_size(entry.stat().st_size)}')
    if len(entries) > DIR_ENTRY_LIMIT:
        lines.append(f'  ... {len(entries) - DIR_ENTRY_LIMIT} more')
    return lines


def _peek_csv(path: Path, n: int, max_cols: int) -> list[str]:
    with path.open('r', encoding='utf-8-sig', errors='replace', newline='') as fh:
        sample = fh.read(SNIFF_BYTES)
        fh.seek(0)
        if path.suffix.lower() in ('.tsv', '.tab'):
            delim = '\t'
        else:
            try:
                delim = csv.Sniffer().sniff(sample, delimiters=',;\t|').delimiter
            except csv.Error:
                delim = ','
        reader = csv.reader(fh, delimiter=delim)
        header = next(reader, [])
        rows = [row for _, row in zip(range(n), reader)]
    total, exact = _count_lines(path)
    data_rows = max(total - 1, 0)
    rows_s = f'{data_rows:,}' if exact else f'~{data_rows:,}'
    lines = [_header_line(path, 'csv', f'{rows_s} rows x {len(header)} cols  delim={delim!r}')]
    lines += _render_table(header, rows, max_cols)
    return lines


def _peek_jsonl(path: Path, n: int, max_cols: int) -> list[str]:
    records: list[Any] = []
    bad = 0
    with path.open('r', encoding='utf-8', errors='replace') as fh:
        for raw in fh:
            if len(records) >= n:
                break
            if not raw.strip():
                continue
            try:
                records.append(json.loads(raw))
            except json.JSONDecodeError:
                bad += 1
    total, exact = _count_lines(path)
    lines = [_header_line(path, 'jsonl', f'{"" if exact else "~"}{total:,} lines')]
    if bad:
        lines.append(f'warning: {bad} unparseable line(s) among the first {n + bad}')
    if records and all(isinstance(r, dict) for r in records):
        keys: list[str] = []
        for rec in records:
            keys += [k for k in rec if k not in keys]
        lines += _render_table(keys, [[r.get(k) for k in keys] for r in records], max_cols)
    else:
        lines += [_trunc(json.dumps(r, ensure_ascii=False), LINE_WIDTH) for r in records]
    return lines


def _skeleton(obj: Any, indent: int, depth: int, max_depth: int) -> list[str]:
    pad = '  ' * indent
    if isinstance(obj, dict):
        if depth >= max_depth:
            return [f'{pad}{{{len(obj)} keys: {", ".join(list(map(str, obj))[:10])}{" ..." if len(obj) > 10 else ""}}}']
        out: list[str] = []
        for i, (key, val) in enumerate(obj.items()):
            if i >= SKELETON_KEYS:
                out.append(f'{pad}... {len(obj) - SKELETON_KEYS} more keys')
                break
            out += _describe(str(key), val, indent, depth, max_depth)
        return out
    if isinstance(obj, list):
        return _describe('[0]', obj[0], indent, depth, max_depth) if obj else []
    return [f'{pad}{_trunc(repr(obj), 80)}']


def _describe(label: str, val: Any, indent: int, depth: int, max_depth: int) -> list[str]:
    pad = '  ' * indent
    if isinstance(val, dict):
        if not val or depth + 1 >= max_depth:
            names = ', '.join(list(map(str, val))[:10]) + (' ...' if len(val) > 10 else '')
            return [f'{pad}{label}: {{{len(val)} keys{": " + names if names else ""}}}']
        return [f'{pad}{label}: {{{len(val)} keys}}'] + _skeleton(val, indent + 1, depth + 1, max_depth)
    if isinstance(val, list):
        types = sorted({type(v).__name__ for v in val[:200]})
        head = f'{pad}{label}: list[{len(val)}] of {"|".join(types) or "?"}'
        if val and isinstance(val[0], (dict, list)):
            return [head] + _skeleton(val, indent + 1, depth, max_depth)
        return [head + (f'  e.g. {_trunc(repr(val[:3]), 80)}' if val else '')]
    return [f'{pad}{label}: {type(val).__name__} {_trunc(repr(val), 80)}']


def _peek_json(path: Path, n: int) -> list[str]:
    size = path.stat().st_size
    if size > JSON_LOAD_LIMIT:
        with path.open('r', encoding='utf-8', errors='replace') as fh:
            head = fh.read(2000)
        return [_header_line(path, 'json', 'too large to parse; first 2000 chars:'), head]
    with path.open('r', encoding='utf-8', errors='replace') as fh:
        data = json.load(fh)
    max_depth = max(n, 2)
    return [_header_line(path, 'json', f'skeleton depth={max_depth}')] + _describe('$', data, 0, 0, max_depth)


def _cell_source(cell: dict[str, Any]) -> list[str]:
    src = cell.get('source', '')
    text: str = ''.join(map(str, src)) if isinstance(src, list) else str(src)
    return text.splitlines()


def _join_text(raw: Any) -> list[str]:
    text: str = ''.join(map(str, raw)) if isinstance(raw, list) else str(raw)
    return text.splitlines()


def _output_summary(output: dict[str, Any], show_text: bool, max_lines: int) -> list[str]:
    otype = output.get('output_type', '?')
    if otype == 'error':
        return [f'    !! {output.get("ename")}: {_trunc(output.get("evalue", ""), 200)}']
    text_lines: list[str] = []
    mimes: list[str] = []
    if otype == 'stream':
        raw = output.get('text', '')
        text_lines = _join_text(raw)
        mimes = [f'stream:{output.get("name", "?")}']
    else:
        data = output.get('data', {})
        mimes = sorted(data)
        plain = data.get('text/plain')
        if plain is not None:
            text_lines = _join_text(plain)
    head = f'    -> {otype} [{", ".join(mimes)}] {len(text_lines)} lines'
    if not show_text or not text_lines:
        return [head]
    body = [f'    | {_trunc(t, LINE_WIDTH)}' for t in text_lines[:max_lines]]
    if len(text_lines) > max_lines:
        body.append(f'    | ... {len(text_lines) - max_lines} more lines')
    return [head] + body


def _peek_ipynb(path: Path, n: int, outputs: bool) -> list[str]:
    with path.open('r', encoding='utf-8', errors='replace') as fh:
        nb = json.load(fh)
    cells = nb.get('cells', [])
    kernel = nb.get('metadata', {}).get('kernelspec', {}).get('name', '?')
    counts = {t: sum(1 for c in cells if c.get('cell_type') == t) for t in ('code', 'markdown', 'raw')}
    lines = [_header_line(path, 'ipynb', f'{len(cells)} cells ({counts["code"]} code, {counts["markdown"]} md)  kernel={kernel}')]
    for i, cell in enumerate(cells):
        ctype = cell.get('cell_type', '?')
        src = _cell_source(cell)
        lines.append(f'[{i}] {ctype}  {len(src)} lines')
        lines += [f'    {_trunc(s, LINE_WIDTH)}' for s in src[:n]]
        if len(src) > n:
            lines.append(f'    ... {len(src) - n} more lines')
        for out in cell.get('outputs', []) or []:
            lines += _output_summary(out, outputs, n)
    return lines


def _peek_parquet(path: Path, n: int, max_cols: int) -> list[str]:
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(path)
    meta = pf.metadata
    schema = pf.schema_arrow
    lines = [_header_line(path, 'parquet', f'{meta.num_rows:,} rows x {meta.num_columns} cols  {meta.num_row_groups} row groups')]
    nulls: dict[str, int | None] = {}
    for ci in range(meta.num_columns):
        name = meta.schema.column(ci).path
        total: int | None = 0
        for rg in range(meta.num_row_groups):
            stats = meta.row_group(rg).column(ci).statistics
            count = stats.null_count if stats is not None and getattr(stats, 'has_null_count', False) else None
            total = None if total is None or count is None else total + count
        nulls[name] = total
    lines.append('schema (name: type  nulls):')
    for field in list(schema)[:max_cols * 2]:
        null_s = nulls.get(field.name)
        lines.append(f'  {field.name}: {field.type}  nulls={"?" if null_s is None else f"{null_s:,}"}')
    if len(schema) > max_cols * 2:
        lines.append(f'  ... {len(schema) - max_cols * 2} more columns')
    batch = next(pf.iter_batches(batch_size=max(n, 1)), None)
    if batch is not None:
        recs = batch.slice(0, n).to_pylist()
        header = list(schema.names)
        lines += _render_table(header, [[r.get(h) for h in header] for r in recs], max_cols)
    return lines


def _peek_arrow(path: Path, n: int, max_cols: int) -> list[str]:
    from pyarrow import feather

    tbl = feather.read_table(path, memory_map=True)
    lines = [_header_line(path, 'arrow', f'{tbl.num_rows:,} rows x {tbl.num_columns} cols')]
    lines += [f'  {f.name}: {f.type}  nulls={tbl.column(f.name).null_count:,}' for f in list(tbl.schema)[:max_cols * 2]]
    recs = tbl.slice(0, n).to_pylist()
    lines += _render_table(tbl.column_names, [[r.get(h) for h in tbl.column_names] for r in recs], max_cols)
    return lines


def _peek_numpy(path: Path) -> list[str]:
    import numpy as np

    if path.suffix.lower() == '.npy':
        arr = np.load(path, mmap_mode='r', allow_pickle=False)
        return [_header_line(path, 'npy', f'shape={arr.shape} dtype={arr.dtype}')]
    lines = [_header_line(path, 'npz')]
    with np.load(path, allow_pickle=False) as archive:
        for key in archive.files[:DIR_ENTRY_LIMIT]:
            arr = archive[key]
            lines.append(f'  {key}: shape={arr.shape} dtype={arr.dtype}')
    return lines


def _peek_text(path: Path, n: int, tail: bool) -> list[str]:
    total, exact = _count_lines(path)
    with path.open('r', encoding='utf-8', errors='replace') as fh:
        if tail:
            picked = list(deque(fh, maxlen=n))
            start = max(total - len(picked), 0) + 1
        else:
            picked = [line for _, line in zip(range(n), fh)]
            start = 1
    where = f'last {len(picked)}' if tail else f'first {len(picked)}'
    lines = [_header_line(path, 'text', f'{"" if exact else "~"}{total:,} lines; showing {where}')]
    lines += [f'{start + i:>6}  {_trunc(line.rstrip(chr(10)), LINE_WIDTH)}' for i, line in enumerate(picked)]
    return lines


def _stats(path: Path) -> list[str]:
    try:
        from .tabular import profile_table, read_table
    except ImportError as exc:
        raise PeekError(f'--stats needs pyarrow: {exc}') from exc
    tbl = read_table(path)
    lines = [f'profile ({tbl.num_rows:,} rows, full scan):', f'  {"column":<28} {"type":<14} {"suggest":<14} {"nulls":>8} {"sentinel":>8} {"distinct":>9}']
    for p in profile_table(tbl):
        lines.append(f'  {_trunc(p.name, 28):<28} {p.raw_type[:14]:<14} {p.suggested_type[:14]:<14} {p.null_count:>8,} {p.sentinel_count:>8,} {p.distinct_count:>9,}')
    return lines


def render_peek(
    path: Path,
    *,
    n: int | None = None,
    tail: bool = False,
    stats: bool = False,
    outputs: bool = False,
    max_cols: int = 12,
    max_chars: int = 8000,
) -> str:
    """Return a bounded, human/agent-readable summary of ``path``."""
    if not path.exists():
        raise PeekError(f'No such file or directory: {path}')
    try:
        lines = _dispatch(path, n=n, tail=tail, stats=stats, outputs=outputs, max_cols=max_cols)
    except ImportError as exc:
        raise PeekError(f'{path.suffix} support needs an optional dependency ({exc.name}): python -m pip install "gdr[tabular]" numpy') from exc
    text = '\n'.join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + f'\n... [truncated at {max_chars} chars; narrow with --n / --max-cols or raise --max-chars]'
    return text


def _dispatch(path: Path, *, n: int | None, tail: bool, stats: bool, outputs: bool, max_cols: int) -> list[str]:
    if path.is_dir():
        lines = _peek_dir(path)
    else:
        ext = path.suffix.lower()
        rows = n if n is not None else 5
        if ext in PARQUET_EXT:
            lines = _peek_parquet(path, rows, max_cols)
        elif ext in ARROW_EXT:
            lines = _peek_arrow(path, rows, max_cols)
        elif ext in ('.npy', '.npz'):
            lines = _peek_numpy(path)
        elif ext in UNSAFE_EXT:
            lines = [_header_line(path, ext.lstrip('.'), 'not loaded: unpickling executes code. Load it deliberately in a script if trusted.')]
        elif ext == '.ipynb':
            lines = _peek_ipynb(path, n if n is not None else 15, outputs)
        elif ext in TABLE_TEXT_EXT:
            lines = _peek_csv(path, rows, max_cols)
        elif ext in JSONL_EXT:
            lines = _peek_jsonl(path, rows, max_cols)
        elif ext == '.json':
            lines = _peek_json(path, n if n is not None else 3)
        elif _is_binary(path):
            lines = [_header_line(path, 'binary', 'unknown binary format; not shown')]
        else:
            lines = _peek_text(path, n if n is not None else 30, tail)
        if stats:
            lines += _stats(path)
    return lines


def peek(
    path: Annotated[Path, 'File or directory to inspect'],
    /,
    n: Annotated[int | None, 'Rows / lines / notebook lines-per-cell / json depth to show'] = None,
    tail: Annotated[bool, 'Show the last lines instead of the first (text/log files)'] = False,
    stats: Annotated[bool, 'Full-scan column profile: types, nulls, sentinels, distinct (tabular, needs pyarrow)'] = False,
    outputs: Annotated[bool, 'Include text outputs of notebook cells'] = False,
    max_cols: Annotated[int, 'Maximum columns rendered in row previews'] = 12,
    max_chars: Annotated[int, 'Hard cap on printed characters'] = 8000,
) -> None:
    """Summarize a data file, notebook, log or directory in bounded output."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors='replace')
    print(render_peek(path, n=n, tail=tail, stats=stats, outputs=outputs, max_cols=max_cols, max_chars=max_chars))
