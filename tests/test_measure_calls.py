"""Per-call savings stay above a floor (scripts/measure_calls.py, offline inputs)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from conftest import REPO


def _measure() -> ModuleType:
    spec = importlib.util.spec_from_file_location('measure_calls', REPO / 'scripts' / 'measure_calls.py')
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


def _page(sections: int = 10, words: int = 500) -> bytes:
    body = ''.join(f'<h2>Section {i}</h2><p>{" ".join(f"word{i}x{j}" for j in range(words))}</p>' for i in range(sections))
    return f'<html><head><title>Doc</title></head><body><main><h1>Doc</h1>{body}</main></body></html>'.encode()


def test_docs_page_by_section_saves_most(tmp_path: Path) -> None:
    [m] = _measure().measure_docs({'https://docs.example.org/en/page': _page()}, tmp_path)
    assert m.naive > 30_000 and m.saved > 0.7, m


def test_peek_and_map_save_most(tmp_path: Path) -> None:
    mc = _measure()
    for m in mc.measure_peek(tmp_path, rows=5_000):
        assert m.saved > 0.95, m
    assert mc.measure_map(REPO / mc.MAP_PACKAGE).saved > 0.6


def test_check_output_is_smaller_than_raw_tools(tmp_path: Path) -> None:
    m = _measure().measure_check(tmp_path, pyright=False)
    assert m.naive > 1_000 and m.saved > 0.3, m
