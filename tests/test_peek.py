from __future__ import annotations

import json
from pathlib import Path

import pytest

from gdr.tools.peek import PeekError, render_peek


def test_csv_counts_rows_and_limits_preview(tmp_path: Path) -> None:
    f = tmp_path / 'd.csv'
    f.write_text('a,b\n' + ''.join(f'{i},x{i}\n' for i in range(100)), encoding='utf-8')
    out = render_peek(f, n=3)
    assert '100 rows x 2 cols' in out
    assert '2 | x2' in out and '3 | x3' not in out


def test_tsv_and_semicolon_delimiters(tmp_path: Path) -> None:
    tsv = tmp_path / 'd.tsv'
    tsv.write_text('a\tb\n1\t2\n', encoding='utf-8')
    semi = tmp_path / 'e.csv'
    semi.write_text('a;b\n1;2\n3;4\n', encoding='utf-8')
    assert "delim='\\t'" in render_peek(tsv)
    assert "delim=';'" in render_peek(semi)


def test_long_cells_are_truncated(tmp_path: Path) -> None:
    f = tmp_path / 'd.csv'
    f.write_text('a\n' + 'z' * 500 + '\n', encoding='utf-8')
    out = render_peek(f)
    assert 'z' * 500 not in out and '...' in out


def test_parquet_schema_nulls_and_head(tmp_path: Path) -> None:
    pa = pytest.importorskip('pyarrow')
    pq = pytest.importorskip('pyarrow.parquet')
    f = tmp_path / 'd.parquet'
    pq.write_table(pa.table({'x': [1, None, 3, 4], 'y': ['a', 'b', None, None]}), f)
    out = render_peek(f, n=2)
    assert '4 rows x 2 cols' in out
    assert 'x: int64  nulls=1' in out and 'y: string  nulls=2' in out
    assert '1 | a' in out and '4 |' not in out


def test_parquet_stats_profile(tmp_path: Path) -> None:
    pa = pytest.importorskip('pyarrow')
    pq = pytest.importorskip('pyarrow.parquet')
    f = tmp_path / 'd.parquet'
    pq.write_table(pa.table({'s': ['1', '2', 'n/a']}), f)
    out = render_peek(f, stats=True)
    assert 'profile (3 rows, full scan)' in out
    assert 'int64' in out


def test_jsonl_table_and_bad_lines(tmp_path: Path) -> None:
    f = tmp_path / 'd.jsonl'
    f.write_text('{"a": 1}\nnot json\n{"a": 2, "b": 3}\n', encoding='utf-8')
    out = render_peek(f)
    assert 'a | b' in out
    assert '1 unparseable' in out


def test_json_skeleton(tmp_path: Path) -> None:
    f = tmp_path / 'd.json'
    f.write_text(json.dumps({'meta': {'v': 1}, 'items': [{'id': i, 'tags': ['t']} for i in range(50)]}), encoding='utf-8')
    out = render_peek(f)
    assert 'items: list[50] of dict' in out
    assert 'id: int 0' in out


def test_notebook_cells_outputs_and_errors(tmp_path: Path) -> None:
    nb = {
        'metadata': {'kernelspec': {'name': 'python3'}},
        'cells': [
            {'cell_type': 'markdown', 'source': ['# Title']},
            {'cell_type': 'code', 'source': [f'x{i} = {i}\n' for i in range(30)],
             'outputs': [{'output_type': 'stream', 'name': 'stdout', 'text': ['hello\n'] * 500}]},
            {'cell_type': 'code', 'source': '1/0', 'outputs': [{'output_type': 'error', 'ename': 'ZeroDivisionError', 'evalue': 'division by zero'}]},
        ],
    }
    f = tmp_path / 'n.ipynb'
    f.write_text(json.dumps(nb), encoding='utf-8')
    out = render_peek(f)
    assert '3 cells (2 code, 1 md)' in out
    assert '... 15 more lines' in out
    assert 'stream:stdout' in out and 'hello' not in out
    assert '!! ZeroDivisionError: division by zero' in out
    assert 'hello' in render_peek(f, outputs=True, n=2)


def test_text_head_and_tail(tmp_path: Path) -> None:
    f = tmp_path / 'r.log'
    f.write_text(''.join(f'line {i}\n' for i in range(1, 101)), encoding='utf-8')
    head = render_peek(f, n=2)
    tail = render_peek(f, n=2, tail=True)
    assert '1  line 1' in head and 'line 3\n' not in head
    assert '100  line 100' in tail and '98  line 98' not in tail


def test_binary_unknown_and_pickle_not_loaded(tmp_path: Path) -> None:
    b = tmp_path / 'x.bin'
    b.write_bytes(b'\x00\x01' * 10)
    p = tmp_path / 'm.pkl'
    p.write_bytes(b'\x80\x04')
    assert 'unknown binary' in render_peek(b)
    assert 'not loaded' in render_peek(p)


def test_directory_listing(tmp_path: Path) -> None:
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'a.csv').write_text('a\n', encoding='utf-8')
    out = render_peek(tmp_path)
    assert 'sub/' in out and '.csv=1' in out


def test_max_chars_cap(tmp_path: Path) -> None:
    f = tmp_path / 'r.txt'
    f.write_text('y' * 200 + '\n' * 1, encoding='utf-8')
    out = render_peek(f, max_chars=50)
    assert out.endswith('raise --max-chars]')


def test_missing_path_raises(tmp_path: Path) -> None:
    with pytest.raises(PeekError):
        render_peek(tmp_path / 'nope.csv')
