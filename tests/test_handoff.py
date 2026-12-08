from __future__ import annotations

import json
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


def _transcript(path: Path) -> Path:
    rows = [
        {'type': 'user', 'message': {'role': 'user', 'content': '<ide_opened_file>x.py</ide_opened_file>fix the parser'}},
        {'type': 'user', 'isMeta': True, 'message': {'role': 'user', 'content': 'meta noise'}},
        {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'content': 'tool noise'}]}},
        {'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Done; next is tests.'}]}},
        {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': '<system-reminder>r</system-reminder>'}]}},
    ]
    path.write_text('\n'.join(json.dumps(r) for r in rows) + '\nnot json\n', encoding='utf-8')
    return path


def test_read_transcript_filters_noise(tmp_path: Path) -> None:
    prompts, last, notes = h.read_transcript(_transcript(tmp_path / 't.jsonl'))
    assert prompts == ['fix the parser']
    assert last == 'Done; next is tests.'
    assert notes == ['1 unparseable transcript line(s) skipped']


def test_hook_flow(repo: Path) -> None:
    transcript = _transcript(repo / 't.jsonl')
    out = h.run_hook({'hook_event_name': 'PreCompact', 'trigger': 'auto', 'cwd': str(repo), 'transcript_path': str(transcript)})
    assert out == h.COMPACT_INSTRUCTIONS
    assert 'fix the parser' in (repo / '.claude' / 'handoff' / 'auto.md').read_text(encoding='utf-8')
    h.run_hook({'hook_event_name': 'PostCompact', 'cwd': str(repo), 'compact_summary': 'we did X'})
    assert 'we did X' in (repo / '.claude' / 'handoff' / 'compact-summary.md').read_text(encoding='utf-8')
    assert 'pre-compaction snapshot' in h.run_hook({'hook_event_name': 'SessionStart', 'source': 'clear', 'cwd': str(repo)})
    h.write_handoff(GOOD, repo)
    assert h.run_hook({'hook_event_name': 'SessionStart', 'source': 'startup', 'cwd': str(repo)}).startswith('[gdr] Handoff "fix parser"')
    assert '## Goal' in h.run_hook({'hook_event_name': 'SessionStart', 'source': 'compact', 'cwd': str(repo)})
    assert h.run_hook({'hook_event_name': 'SessionStart', 'source': 'resume', 'cwd': str(repo)}) == ''


def test_hook_outside_project_writes_nothing(tmp_path: Path) -> None:
    out = h.run_hook({'hook_event_name': 'PreCompact', 'cwd': str(tmp_path)})
    assert out == h.COMPACT_INSTRUCTIONS
    assert not (tmp_path / '.claude').exists()


def test_hook_script_fails_open() -> None:
    proc = subprocess.run(['python', str(REPO / 'claude' / 'hooks' / 'handoff_hook.py')], input='not json', capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and 'skipped' in proc.stderr


def test_status_line_colors(repo: Path) -> None:
    base = {'model': {'display_name': 'M'}, 'workspace': {'current_dir': str(repo)}}
    assert h.render_status({**base, 'context_window': {'used_percentage': 10}}) == 'M | main | ctx 10%'
    assert '\033[33m' in h.render_status({**base, 'context_window': {'used_percentage': 65}})
    assert '-> /handoff' in h.render_status({**base, 'context_window': {'used_percentage': 80}})
    assert h.render_status({**base, 'context_window': {'used_percentage': None}}) == 'M | main'
