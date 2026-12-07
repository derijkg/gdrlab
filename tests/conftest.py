from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[1]


def load_hook(name: str) -> ModuleType:
    path = REPO / 'claude' / 'hooks' / f'{name}.py'
    spec = importlib.util.spec_from_file_location(f'gdr_hook_{name}', path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope='session')
def guard() -> ModuleType:
    return load_hook('guard')
