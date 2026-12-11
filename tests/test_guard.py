from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from conftest import REPO


def _read(guard: ModuleType, path: Path, limit: int | None = None) -> str | None:
    return guard.evaluate({'tool_name': 'Read', 'tool_input': {'file_path': str(path), 'limit': limit}, 'cwd': str(path.parent)})


def _bash(guard: ModuleType, cmd: str, cwd: Path) -> str | None:
    return guard.evaluate({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': str(cwd)})


def test_read_blocks_parquet_even_with_limit(guard: ModuleType, tmp_path: Path) -> None:
    f = tmp_path / 'd.parquet'
    f.write_bytes(b'PAR1')
    reason = _read(guard, f, limit=10)
    assert reason and 'gdr peek' in reason


def test_read_large_csv_blocked_unless_limited(guard: ModuleType, tmp_path: Path) -> None:
    f = tmp_path / 'd.csv'
    f.write_text('a,b\n' * 40_000, encoding='utf-8')
    assert _read(guard, f) is not None
    assert _read(guard, f, limit=50) is None


def test_read_small_files_and_code_allowed(guard: ModuleType, tmp_path: Path) -> None:
    small = tmp_path / 's.csv'
    small.write_text('a\n1\n', encoding='utf-8')
    code = tmp_path / 'big.py'
    code.write_text('x = 1\n' * 100_000, encoding='utf-8')
    img = tmp_path / 'p.png'
    img.write_bytes(b'\x89PNG' * 100_000)
    assert _read(guard, small) is None
    assert _read(guard, code) is None
    assert _read(guard, img) is None


def test_read_missing_file_allowed(guard: ModuleType, tmp_path: Path) -> None:
    assert _read(guard, tmp_path / 'nope.parquet') is None


def test_bash_cat_binary_and_large_blocked(guard: ModuleType, tmp_path: Path) -> None:
    (tmp_path / 'big.jsonl').write_text('{"a": 1}\n' * 20_000, encoding='utf-8')
    assert _bash(guard, 'cat data/x.parquet | wc -l', tmp_path) is not None
    assert _bash(guard, 'cd x && cat big.jsonl', tmp_path) is not None
    assert _bash(guard, 'head -n 5 data/x.pkl', tmp_path) is not None


def test_bash_head_on_text_and_other_commands_allowed(guard: ModuleType, tmp_path: Path) -> None:
    (tmp_path / 'big.csv').write_text('a\n' * 100_000, encoding='utf-8')
    assert _bash(guard, 'head -n 5 big.csv', tmp_path) is None
    assert _bash(guard, 'python -m pytest -q', tmp_path) is None
    assert _bash(guard, 'git log --oneline "x.parquet"', tmp_path) is None
    assert _bash(guard, "echo 'unbalanced", tmp_path) is None


def _run_hook(payload: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    import os
    env = {**os.environ, **(env_extra or {})}
    return subprocess.run([sys.executable, str(REPO / 'claude' / 'hooks' / 'guard.py')], input=payload,
                          capture_output=True, text=True, env=env, check=False)


def test_hook_process_exit_codes() -> None:
    blocked = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'cat a.parquet'}, 'cwd': '.'})
    proc = _run_hook(blocked)
    assert proc.returncode == 2 and '[gdr guard]' in proc.stderr
    assert _run_hook(blocked, {'CLAUDE_PLUGIN_OPTION_GUARD': 'off'}).returncode == 0
    assert _run_hook('not json').returncode == 0


def _fetch(guard: ModuleType, url: str) -> str | None:
    return guard.evaluate({'tool_name': 'WebFetch', 'tool_input': {'url': url, 'prompt': 'p'}, 'cwd': '.'})


def test_webfetch_steered_only_for_whole_page_hosts(guard: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    reason = _fetch(guard, 'https://code.claude.com/docs/en/settings')
    assert reason is not None and 'gdr fetch "https://code.claude.com/docs/en/settings"' in reason
    assert _fetch(guard, 'https://arxiv.org/abs/2310.03395') is None
    assert _fetch(guard, 'https://example.org/docs/page') is None
    monkeypatch.setenv('CLAUDE_PLUGIN_OPTION_FETCH_HOSTS', 'example.org, other.net')
    assert _fetch(guard, 'https://example.org/docs/page') is not None


def test_pth_in_site_packages_is_text(guard: ModuleType, tmp_path: Path) -> None:
    site = tmp_path / 'Lib' / 'site-packages'
    site.mkdir(parents=True)
    (site / '__editable__.x-1.0.pth').write_text('E:/code/x/src\n', encoding='utf-8')
    (tmp_path / 'model.pth').write_bytes(b'\x00' * 10)
    assert _bash(guard, f'cat "{site / "__editable__.x-1.0.pth"}"', tmp_path) is None
    assert _bash(guard, 'cat model.pth', tmp_path) is not None
