from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from gdr.tools import tokens as tk


def _asst(req: str, fresh: int, write: int, read: int, out: int = 1, *, model: str = 'm-main', side: bool = False,
          content: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        'type': 'assistant', 'requestId': req, 'isSidechain': side,
        'message': {'model': model, 'content': content or [],
                    'usage': {'input_tokens': fresh, 'cache_creation_input_tokens': write,
                              'cache_read_input_tokens': read, 'output_tokens': out}},
    }


def _write(path: Path, entries: list[Any], raw: list[str] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join([json.dumps(e) for e in entries] + (raw or [])) + '\n', encoding='utf-8')
    return path


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake projects root with a folder (upper-case drive letter) matching the cwd slug."""
    cwd = tmp_path / 'My Proj_1'
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    root = tmp_path / 'projects'
    folder = root / tk.project_slug(Path.cwd()).upper()
    folder.mkdir(parents=True)
    monkeypatch.setattr(tk, 'PROJECTS', root)
    return folder


def test_dedupe_by_request_id() -> None:
    rows = tk.requests([_asst('r1', 1, 2, 3), _asst('r1', 1, 2, 3), _asst('r2', 4, 5, 6)])
    assert [tk._context(r) for r in rows] == [6, 15]  # pyright: ignore[reportPrivateUsage]


def test_sidechain_excluded_from_main_and_selectable() -> None:
    entries = [_asst('r1', 1, 0, 0), _asst('s1', 9, 0, 0, side=True)]
    assert len(tk.requests(entries)) == 1
    assert [r['fresh'] for r in tk.requests(entries, sidechain=True)] == [9]


def test_main_model_filter() -> None:
    rows = tk.requests([_asst('a', 1, 0, 0), _asst('b', 2, 0, 0), _asst('c', 100, 0, 0, model='m-small')])
    model, kept = tk.main_rows(rows)
    assert model == 'm-main' and len(kept) == 2


def test_history_by_tool() -> None:
    entries: list[dict[str, Any]] = [
        _asst('r1', 1, 0, 0, content=[{'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': 'ls'}},
                                       {'type': 'tool_use', 'id': 't2', 'name': 'Read', 'input': {'p': 'x'}}]),
        {'type': 'user', 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': 't1', 'content': 'a' * 100},
            {'type': 'tool_result', 'tool_use_id': 't2', 'content': [{'type': 'text', 'text': 'b' * 40}]}]}},
        {'type': 'user', 'isSidechain': True, 'message': {'content': 'ignored sidechain text'}},
        {'type': 'user', 'message': {'content': 'hello'}},
    ]
    by_source, results = tk.history(entries)
    assert by_source['Bash results'] == 100 and by_source['Read results'] == 40
    assert by_source['user text'] == 5
    assert results[0] == (100, 'Bash', '{"command": "ls"}')


def test_history_counts_repeated_tool_ids_once() -> None:
    use = {'type': 'tool_use', 'id': 't1', 'name': 'WebFetch', 'input': {'url': 'u'}}
    result = {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'p' * 50}]}}
    by_source, results = tk.history([_asst('r1', 1, 0, 0, content=[use]), _asst('r1', 1, 0, 0, content=[use]), result, result])
    assert by_source['WebFetch results'] == 50
    assert by_source['tool-call inputs'] == len(json.dumps({'url': 'u'}))
    assert len(results) == 1


def test_simulate_resets_hand_computed() -> None:
    # contexts 10,30,50,20; threshold 40, restart 5:
    # cur 10 -> 30 -> 50 (>40, reset to 5) -> 5 (drop ignored); processed 10+30+5+5 = 50
    assert tk.simulate_resets([10, 30, 50, 20], 40, 5) == (50, 1)
    assert tk.simulate_resets([10, 30], 100, 5) == (40, 0)


def test_find_transcript_path_prefix_latest_and_case_insensitive_slug(project: Path) -> None:
    old = _write(project / 'aaaa1111-x.jsonl', [_asst('r', 1, 0, 0)])
    new = _write(project / 'bbbb2222-y.jsonl', [_asst('r', 1, 0, 0)])
    os.utime(old, (1_000, 1_000))
    os.utime(new, (2_000, 2_000))
    assert tk.find_transcript(None) == new
    assert tk.find_transcript('aaaa') == old
    assert tk.find_transcript(str(old)) == old
    with pytest.raises(tk.TokensError, match='no transcript for zzz'):
        tk.find_transcript('zzz')


def test_missing_projects_root_is_a_clear_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tk, 'PROJECTS', tmp_path / 'nope')
    with pytest.raises(tk.TokensError, match='no transcript'):
        tk.find_transcript(None)


def test_list_shows_ten_most_recent(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for i in range(12):
        f = _write(project / f'{i:08d}-id.jsonl', [_asst('r', 100, 0, 0), _asst('q', 300 + i, 0, 0)])
        os.utime(f, (1_000 + i, 1_000 + i))
    tk.tokens(None, list=True)
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 10
    assert lines[0].startswith('00000011') and '2 requests' in lines[0] and 'max context 311' in lines[0]
    assert not any(line.startswith('00000001') for line in lines)


def test_unreadable_lines_are_counted_and_reported(tmp_path: Path) -> None:
    f = _write(tmp_path / 's.jsonl', [_asst('r1', 10, 0, 0)], raw=['{not json', '[1, 2]', ''])
    entries, bad = tk.load(f)
    assert len(entries) == 1 and bad == 2
    assert '(2 unreadable lines skipped)' in tk.render_tokens(f)


def test_report_numbers_and_subagent_line(tmp_path: Path) -> None:
    f = _write(tmp_path / 'sess.jsonl', [_asst('r1', 10, 20, 70), _asst('r2', 0, 10, 190)])
    out = tk.render_tokens(f, thresholds='100,1000')
    assert '2 requests on m-main' in out and 'input processed 300:' in out
    assert 'context per request: first 100, median 150, max 200' in out
    assert 'subagents:' not in out
    _write(tmp_path / 'sess' / 'subagents' / 'agent-1.jsonl', [_asst('s1', 5, 0, 5, side=True)])
    assert 'subagents: 1 requests, 10 input processed; main + subagents = 310' in tk.render_tokens(f)


def test_no_requests_is_an_error(tmp_path: Path) -> None:
    f = _write(tmp_path / 'e.jsonl', [{'type': 'user', 'message': {'content': 'hi'}}])
    with pytest.raises(tk.TokensError, match='no API requests'):
        tk.render_tokens(f)
