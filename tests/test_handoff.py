from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from conftest import REPO

from gdr.tools import handoff as h

GOOD = """# Handoff: fix parser
## Goal
Make the parser strict.
## Next step
Edit `pkg/core.py::parse` to raise on blanks.
## Dead ends
- Regex approach: too slow.
## Decisions
- Raise, not warn: callers swallow warnings.
## Scratch
free notes
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(['git', *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    (tmp_path / 'pkg').mkdir()
    (tmp_path / 'pkg' / 'core.py').write_text('LIMIT = 3\n\n\ndef parse(x):\n    return x\n\n\nclass Box:\n    def size(self):\n        return 1\n', encoding='utf-8')
    _git(tmp_path, 'add', '.')
    _git(tmp_path, 'commit', '-q', '-m', 'init')
    return tmp_path


def test_vendored_copy_matches_package() -> None:
    package = (REPO / 'src' / 'gdr' / 'tools' / 'handoff.py').read_text(encoding='utf-8')
    vendored = (REPO / 'claude' / 'hooks' / 'gdr_handoff.py').read_text(encoding='utf-8')
    assert vendored == package, 'run: cp src/gdr/tools/handoff.py claude/hooks/gdr_handoff.py'


def test_parse_sections_title_and_unknown() -> None:
    doc = h.parse_handoff(GOOD)
    assert doc.title == 'fix parser'
    assert list(doc.sections) == ['Goal', 'Next step', 'Dead ends', 'Decisions', 'Scratch']
    assert doc.unknown == ['Scratch']
    assert doc.anchors() == [('pkg/core.py', 'parse')]


def test_find_symbol(repo: Path) -> None:
    path = repo / 'pkg' / 'core.py'
    assert h.find_symbol(path, 'parse') == (4, None)
    assert h.find_symbol(path, 'Box.size') == (9, None)
    assert h.find_symbol(path, 'LIMIT') == (1, None)
    assert h.find_symbol(path, 'nope') == (None, 'symbol not found')
    assert h.find_symbol(repo / 'missing.py', 'x') == (None, 'file missing')


def test_write_rejects_missing_required_and_writes_nothing(repo: Path) -> None:
    with pytest.raises(h.HandoffError, match='Next step'):
        h.write_handoff('# Handoff: x\n## Goal\ng\n', repo)
    assert not (repo / '.claude' / 'handoff' / 'HANDOFF.md').exists()


def test_write_rejects_too_long(repo: Path) -> None:
    text = GOOD + '\n'.join(f'- line {i}' for i in range(h.MAX_LINES))
    with pytest.raises(h.HandoffError, match='too long'):
        h.write_handoff(text, repo)


def test_write_stamps_and_self_ignores(repo: Path) -> None:
    target, result = h.write_handoff(GOOD, repo)
    text = target.read_text(encoding='utf-8')
    assert text.startswith('<!-- gdr-handoff: written=') and 'branch=main' in text
    assert any('Scratch' in w for w in result.warnings)
    assert (target.parent / '.gitignore').read_text(encoding='utf-8').strip().endswith('*')
    status = subprocess.run(['git', 'status', '--porcelain'], cwd=repo, capture_output=True, text=True, check=True).stdout
    assert '.claude' not in status
    # rewriting replaces the old stamp instead of stacking a second one
    h.write_handoff(text, repo)
    assert target.read_text(encoding='utf-8').count('gdr-handoff:') == 1


def test_show_core_live_header_and_anchor_lines(repo: Path) -> None:
    h.write_handoff(GOOD, repo)
    out = h.render_show(repo)
    assert '## Goal' in out and '## Next step' in out and '## Decisions' not in out
    assert '`pkg/core.py::parse` (L4)' in out
    assert 'now main @' in out and 'WARN' not in out
    assert 'decisions (1 lines)' in out
    picked = h.render_show(repo, sections=['decis'])
    assert '## Decisions' in picked and '## Goal' not in picked


def test_show_flags_changes_and_branch_switch(repo: Path) -> None:
    h.write_handoff(GOOD, repo)
    _git(repo, 'checkout', '-q', '-b', 'other')
    core = repo / 'pkg' / 'core.py'
    core.write_text('\n\n' + core.read_text(encoding='utf-8'), encoding='utf-8')
    _git(repo, 'commit', '-qam', 'shift')
    out = h.render_show(repo)
    assert 'written on branch main, current branch is other' in out
    assert 'anchored files changed since the handoff: pkg/core.py' in out
    assert '1 commit(s) since' in out
    assert '(L6)' in out


def test_show_without_handoff(repo: Path) -> None:
    assert 'No handoff' in h.render_show(repo)
    assert h.render_pointer(repo) is None


def test_hook_flow(repo: Path) -> None:
    assert h.run_hook({'hook_event_name': 'PreCompact', 'trigger': 'auto', 'cwd': str(repo)}) == h.COMPACT_INSTRUCTIONS
    assert h.run_hook({'hook_event_name': 'PostCompact', 'cwd': str(repo), 'compact_summary': 'we did X'}) == ''
    assert not (repo / '.claude').exists()  # compaction writes nothing: the transcript keeps the summary
    assert h.run_hook({'hook_event_name': 'SessionStart', 'source': 'clear', 'cwd': str(repo)}) == ''
    h.write_handoff(GOOD, repo)
    assert h.run_hook({'hook_event_name': 'SessionStart', 'source': 'startup', 'cwd': str(repo)}).startswith('[gdr] Handoff "fix parser"')
    after_compact = h.run_hook({'hook_event_name': 'SessionStart', 'source': 'compact', 'cwd': str(repo)})
    assert after_compact.startswith('[gdr] Handoff "fix parser"') and 'gdr handoff show --section' in after_compact
    assert '## Goal' not in after_compact
    assert '## Goal' in h.run_hook({'hook_event_name': 'SessionStart', 'source': 'clear', 'cwd': str(repo)})
    assert h.run_hook({'hook_event_name': 'SessionStart', 'source': 'resume', 'cwd': str(repo)}) == ''


def test_hook_outside_project_writes_nothing(tmp_path: Path) -> None:
    out = h.run_hook({'hook_event_name': 'PreCompact', 'cwd': str(tmp_path)})
    assert out == h.COMPACT_INSTRUCTIONS
    assert not (tmp_path / '.claude').exists()


def test_hook_script_fails_open() -> None:
    proc = subprocess.run(['python', str(REPO / 'claude' / 'hooks' / 'handoff_hook.py')], input='not json', capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and 'skipped' in proc.stderr


def test_status_line_tokens_follow_the_handoff_threshold(repo: Path, tmp_path: Path) -> None:
    base = {'model': {'display_name': 'M'}, 'workspace': {'current_dir': str(repo)}}
    settings = tmp_path / 'settings.json'

    def status(window: dict[str, object]) -> str:
        return h.render_status({**base, 'context_window': window}, env={}, settings=settings)

    assert status({'total_input_tokens': 10_400}) == 'M | main | ctx 10k'
    assert '\033[33mctx 160k\033[0m' in status({'total_input_tokens': 160_000})  # 3/4 of the default 200k
    assert '\033[31mctx 205k -> /handoff\033[0m' in status({'total_input_tokens': 205_000})
    assert status({'used_percentage': 10, 'context_window_size': 1_000_000}) == 'M | main | ctx 100k'
    assert status({'used_percentage': None}) == 'M | main'
    settings.write_text(json.dumps({'pluginConfigs': {'gdr@gdr': {'options': {'handoff_threshold': 300_000}}}}), encoding='utf-8')
    assert '\033[33mctx 230k\033[0m' in status({'total_input_tokens': 230_000})
    h.write_handoff(GOOD, repo)
    assert 'ctx 305k -> /clear' in status({'total_input_tokens': 305_000}) and 'handoff 0m' in status({})
    assert '\033[31m' in h.render_status({**base, 'context_window': {'total_input_tokens': 50_000}}, crit=40_000, env={}, settings=settings)


def test_handoff_options_from_environment_then_settings(tmp_path: Path) -> None:
    settings = tmp_path / 'settings.json'
    assert h.handoff_options({}, settings) == ('remind', h.DEFAULT_THRESHOLD)  # no settings file
    settings.write_text(json.dumps({'pluginConfigs': {'other@x': {'options': {'handoff_mode': 'off'}},
                                                      'gdr@market': {'options': {'handoff_mode': 'Remind', 'handoff_threshold': 250_000}}}}),
                        encoding='utf-8')
    assert h.handoff_options({}, settings) == ('remind', 250_000)
    env = {'CLAUDE_PLUGIN_OPTION_HANDOFF_MODE': 'off', 'CLAUDE_PLUGIN_OPTION_HANDOFF_THRESHOLD': '150000'}
    assert h.handoff_options(env, settings) == ('off', 150_000)
    bad = {'CLAUDE_PLUGIN_OPTION_HANDOFF_MODE': 'loud', 'CLAUDE_PLUGIN_OPTION_HANDOFF_THRESHOLD': 'lots'}
    assert h.handoff_options(bad, settings) == (h.DEFAULT_MODE, h.DEFAULT_THRESHOLD)


def _transcript(path: Path, contexts: list[int], sidechain_last: int | None = None) -> Path:
    entries = [{'type': 'assistant', 'message': {'usage': {'input_tokens': 2, 'cache_creation_input_tokens': 1_000,
                                                           'cache_read_input_tokens': c - 1_002, 'output_tokens': 7}}}
               for c in contexts]
    if sidechain_last is not None:
        entries.append({'type': 'assistant', 'isSidechain': True, 'message': {'usage': {'input_tokens': sidechain_last}}})
    path.write_text('\n'.join(json.dumps(e) for e in entries + [{'type': 'user', 'message': {'content': 'hi'}}]) + '\n', encoding='utf-8')
    return path


def test_last_context_skips_subagents_and_cut_lines(tmp_path: Path) -> None:
    t = _transcript(tmp_path / 's.jsonl', [50_000, 120_000], sidechain_last=900_000)
    assert h.last_context(t) == 120_000
    assert h.last_context(t, tail=len(t.read_bytes()) - 5) == 120_000  # first line cut by the tail window
    assert h.last_context(_transcript(tmp_path / 'e.jsonl', [])) is None


def test_nudge_once_per_crossing_with_modes(tmp_path: Path) -> None:
    t = tmp_path / 's.jsonl'
    env = {'CLAUDE_PLUGIN_DATA': str(tmp_path / 'data'), 'CLAUDE_PLUGIN_OPTION_HANDOFF_THRESHOLD': '200000'}
    base = {'hook_event_name': 'UserPromptSubmit', 'transcript_path': str(t), 'session_id': 's1', 'prompt': 'go on'}

    def nudge(context: int, mode: str = 'write', **extra: str) -> str:
        _transcript(t, [10_000, context])
        return h.render_nudge({**base, **extra}, env={**env, 'CLAUDE_PLUGIN_OPTION_HANDOFF_MODE': mode}, settings=tmp_path / 'none.json')

    assert nudge(150_000) == ''
    out = json.loads(nudge(205_000))
    assert 'context 205k is past 200k' in out['systemMessage']
    assert 'past the handoff threshold of 200k' in out['hookSpecificOutput']['additionalContext']
    assert nudge(260_000) == ''  # same crossing
    assert nudge(301_000) != ''  # the next one, at 300k
    assert nudge(120_000) == '' and nudge(210_000) != ''  # a drop (compaction) re-arms the threshold
    assert nudge(400_000, prompt='/gdr:handoff') == '' and nudge(450_000) == ''  # the user is already on it
    remind = json.loads(nudge(205_000, mode='remind', session_id='s2'))
    assert remind == {'systemMessage': 'gdr: context 205k is past 200k. Write a handoff (/gdr:handoff), then /clear.'}
    assert nudge(205_000, mode='off', session_id='s3') == ''
    assert h.render_nudge({**base, 'transcript_path': str(tmp_path / 'missing.jsonl')}, env=env) == ''


def test_nudge_through_the_hook_script(tmp_path: Path) -> None:
    payload = {'hook_event_name': 'UserPromptSubmit', 'session_id': 'x', 'prompt': 'next', 'cwd': str(tmp_path),
               'transcript_path': str(_transcript(tmp_path / 's.jsonl', [230_000]))}
    env = {**os.environ, 'CLAUDE_PLUGIN_DATA': str(tmp_path / 'data'), 'CLAUDE_PLUGIN_OPTION_HANDOFF_MODE': 'write',
           'CLAUDE_PLUGIN_OPTION_HANDOFF_THRESHOLD': '200000'}
    proc = subprocess.run(['python', str(REPO / 'claude' / 'hooks' / 'handoff_hook.py')], input=json.dumps(payload),
                          capture_output=True, text=True, check=False, env=env)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)['hookSpecificOutput']['hookEventName'] == 'UserPromptSubmit'
    assert not (tmp_path / '.claude').exists()
