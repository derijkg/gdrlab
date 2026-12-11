from __future__ import annotations

import json
import os
import re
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
        {'type': 'api-request-blob', 'message': {'content': [{'type': 'text', 'text': 'ignored copy of a request'}]}},
        {'type': 'user', 'message': {'content': 'hello'}},
    ]
    by_source, results = tk.history(entries)
    assert by_source['Bash results'] == 100 and by_source['Read results'] == 40
    assert by_source['user text'] == 5
    assert results[0] == (100, 'Bash', 'ls')


def test_history_counts_repeated_tool_ids_once() -> None:
    use = {'type': 'tool_use', 'id': 't1', 'name': 'WebFetch', 'input': {'url': 'u'}}
    result = {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'p' * 50}]}}
    by_source, results = tk.history([_asst('r1', 1, 0, 0, content=[use]), _asst('r1', 1, 0, 0, content=[use]), result, result])
    assert by_source['WebFetch results'] == 50
    assert by_source['tool-call inputs'] == len(json.dumps({'url': 'u'}))
    assert len(results) == 1


def test_previews_are_readable(tmp_path: Path) -> None:
    root = str(tmp_path)
    assert tk.preview({'file_path': str(tmp_path / 'src' / 'a.py')}, root) == 'src/a.py'
    assert tk.preview({'command': f'cd "{root}" && pytest -q'}, root) == 'pytest -q'
    assert tk.preview({'command': 'cd /elsewhere && ls'}, root) == 'cd /elsewhere && ls'
    assert tk.preview({'command': 'printf a\n   b'}) == 'printf a b'
    assert tk.preview({'pattern': 'def x', 'path': str(tmp_path / 'src')}, root) == 'def x in src'
    assert tk.preview({'url': 'https://example.org/docs'}) == 'https://example.org/docs'
    assert tk.preview({'p': 'x'}) == '{"p": "x"}'
    assert tk.preview({'command': 'x' * 500}).endswith('...') and len(tk.preview({'command': 'x' * 500})) == tk.PREVIEW_CHARS


def test_report_lines_fit_the_width(tmp_path: Path) -> None:
    long_command = f'cd "{tmp_path}" && ' + ' '.join(['python -m pytest -q --tb=short'] * 10)
    uses = [{'type': 'tool_use', 'id': 't1', 'name': 'Read', 'input': {'file_path': str(tmp_path / 'src' / 'a.py')}},
            {'type': 'tool_use', 'id': 't2', 'name': 'Bash', 'input': {'command': long_command}}]
    results = {'type': 'user', 'cwd': str(tmp_path), 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 't1', 'content': 'a' * 300},
        {'type': 'tool_result', 'tool_use_id': 't2', 'content': 'b' * 200}]}}
    f = _write(tmp_path / 's.jsonl', [{**_asst('r1', 10, 1_000, 100_000, content=uses), 'cwd': str(tmp_path)}, results,
                                      _asst('r2', 10, 2_000, 101_000), {'type': 'cost-state', 'totalCostUSD': 1.5}])
    _write(tmp_path / 's' / 'subagents' / 'agent-1.jsonl', [_asst('s1', 5, 0, 5, side=True)], raw=['{bad'])
    lines = tk.render_tokens(f).splitlines()
    assert [line for line in lines if len(line) > tk.WIDTH] == []
    assert any(line.endswith('Read  src/a.py') for line in lines)
    assert any(line.lstrip().startswith('200  Bash  python -m pytest -q') and line.endswith('...') for line in lines)


def test_thinking_is_output_minus_visible_output(tmp_path: Path) -> None:
    assert tk.thinking_tokens(1_000, 700) == 800 and tk.thinking_tokens(10, 700) == 0
    text = {'type': 'text', 'text': 'x' * 350}
    f = _write(tmp_path / 's.jsonl', [_asst('r1', 10, 0, 0, 600, content=[text])])
    assert 'output           600, of which thinking ~500 (estimated: output minus visible output)' in tk.render_tokens(f)


def _row(write: int, read: int, out: int, *, fresh: int = 0, write_1h: int | None = None) -> dict[str, Any]:
    return {'fresh': fresh, 'write': write, 'write_1h': write if write_1h is None else write_1h, 'read': read, 'output': out}


def test_cost_weights_and_1h_split() -> None:
    # 10 fresh x1 + 60 5-minute writes x1.25 + 40 1-hour writes x2 + 1000 reads x0.05 + 20 output x5
    assert tk.cost(_row(100, 1000, 20, fresh=10, write_1h=40)) == 315
    usage = {'type': 'assistant', 'requestId': 'r', 'message': {'model': 'm', 'usage': {
        'input_tokens': 1, 'cache_creation_input_tokens': 100, 'cache_read_input_tokens': 5, 'output_tokens': 2,
        'cache_creation': {'ephemeral_5m_input_tokens': 60, 'ephemeral_1h_input_tokens': 40}}}}
    assert tk.requests([usage])[0]['write_1h'] == 40
    assert tk.requests([_asst('r', 1, 100, 5)])[0]['write_1h'] == 0


def test_simulate_resets_hand_computed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in [('HANDOFF_REQUESTS', 1), ('HANDOFF_WRITES', 10), ('RESUME_REQUESTS', 1), ('RESUME_WRITES', 20),
                        ('RESUME_OUTPUT', 2)]:
        monkeypatch.setattr(tk, name, value)
    rows = [_row(100, 0, 10), _row(50, 100, 10), _row(60, 150, 10)]  # contexts 100, 150, 210
    # no reset: processed 100+150+210; cost (200+50) + (100+5+50) + (120+7.5+50)
    assert tk.simulate_resets(rows, 1_000, 40, 7) == (460, 582.5, 0)
    # threshold 200: the third request passes it at 210. The reset processes 210+40 and costs 250*0.05 + (10+20)*2
    # + (7+2)*5 = 117.5. The request then runs at 40: 40 of its 60 new tokens are kept (80) and it outputs 10 (50).
    assert tk.simulate_resets(rows, 200, 40, 7) == (100 + 150 + 250 + 40, 250 + 155 + 117.5 + 130, 1)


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
    assert lines[0].startswith('00000011') and '2 requests' in lines[0] and re.search(r'max context +311$', lines[0])
    assert not any(line.startswith('00000001') for line in lines)


def test_list_and_report_show_the_latest_title(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    titled = _write(project / 'aaaa1111-x.jsonl', [
        {'type': 'ai-title', 'aiTitle': 'Old title', 'sessionId': 'x'}, _asst('r', 100, 0, 0),
        {'type': 'ai-title', 'aiTitle': 'New title', 'sessionId': 'x'}])
    empty = _write(project / 'bbbb2222-y.jsonl', [{'type': 'ai-title', 'aiTitle': 'No requests yet'}])
    os.utime(titled, (2_000, 2_000))
    os.utime(empty, (1_000, 1_000))
    tk.tokens(None, list=True)
    lines = capsys.readouterr().out.splitlines()
    assert re.search(r'^aaaa1111 .* 1 requests  max context +100  New title$', lines[0])
    assert re.search(r'^bbbb2222 .* 0 requests +No requests yet$', lines[1])
    assert tk.render_tokens(titled).startswith('aaaa1111-x  New title\n1 request on m-main')


def test_unreadable_lines_are_counted_and_reported(tmp_path: Path) -> None:
    f = _write(tmp_path / 's.jsonl', [_asst('r1', 10, 0, 0)], raw=['{not json', '[1, 2]', ''])
    entries, bad = tk.load(f)
    assert len(entries) == 1 and bad == 2
    assert '(2 unreadable lines skipped)' in tk.render_tokens(f)


def test_report_numbers_and_subagent_line(tmp_path: Path) -> None:
    f = _write(tmp_path / 'sess.jsonl', [_asst('r1', 10, 20, 70), _asst('r2', 0, 10, 190)])
    out = tk.render_tokens(f, thresholds='100,1000')
    assert '2 requests on m-main' in out and 'input processed  300: cache read 260, cache write 30, fresh 10' in out
    assert 'context          first 100, median 150, max 200' in out
    assert 'subagents' not in out
    _write(tmp_path / 'sess' / 'subagents' / 'agent-1.jsonl', [_asst('s1', 5, 0, 5, side=True)])
    assert 'subagents        1 request, 10 input processed; with the main conversation 310' in tk.render_tokens(f)


def test_simulation_follows_real_drops_and_matches_actual_without_resets() -> None:
    rows = [_row(100, 0, 1), _row(200, 100, 1), _row(20, 100, 1), _row(30, 120, 1)]  # contexts 100, 300, 120 (compacted), 150
    assert tk.simulate_resets(rows, 1_000, 40, 7) == (670, sum(tk.cost(r) for r in rows), 0)


def test_steady_state_hand_computed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in [('HANDOFF_REQUESTS', 1), ('HANDOFF_WRITES', 10), ('RESUME_REQUESTS', 1), ('RESUME_WRITES', 20),
                        ('RESUME_OUTPUT', 2)]:
        monkeypatch.setattr(tk, name, value)
    # reset at 240: (240+40)*0.05 + 30*2 + 9*5 = 119, spread over (240-40)/10 = 20 requests; reads average 0.05*(40+240)/2
    assert tk.steady_state(10, 100, 240, 40, 7) == pytest.approx(100 + 7 + 119 / 20)
    assert tk.steady_state(10, 100, 40, 40, 7) is None


def test_report_cost_line_and_recorded_cost(tmp_path: Path) -> None:
    f = _write(tmp_path / 's.jsonl', [_asst('r1', 0, 100, 1000, 20), {'type': 'cost-state', 'totalCostUSD': 0.1},
                                      {'type': 'cost-state', 'totalCostUSD': 0.389}])
    out = tk.render_tokens(f, thresholds='500')
    # cost: 100 5-minute writes x1.25 = 125, 1000 reads x0.05 = 50, 20 output x5 = 100
    assert 'cost             275 units (1 unit = one uncached input token)' in out
    assert '                 cache writes 45%, output 36%, cache reads 18%, fresh input 0%' in out
    assert 'Claude Code recorded $0.39 for the session (all models)' in out
    assert re.search(r'^ +500 +1 +[\d,]+ +[+-]\d+% +[\d,]+ +[+-]\d+% +\S+$', out, re.MULTILINE)


def test_no_requests_is_an_error(tmp_path: Path) -> None:
    f = _write(tmp_path / 'e.jsonl', [{'type': 'user', 'message': {'content': 'hi'}}])
    with pytest.raises(tk.TokensError, match='no API requests'):
        tk.render_tokens(f)
