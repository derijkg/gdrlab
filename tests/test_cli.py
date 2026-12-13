from __future__ import annotations

import enum
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

import pytest

from gdrlab.core.cli import RunContext, auto_cli
from gdrlab.core.config import UnknownConfigKeysError


class Color(enum.Enum):
    RED = 1
    BLUE = 2


@dataclass
class Inner:
    lr: float = 0.1
    layers: list[int] = field(default_factory=lambda: [1, 2])


@dataclass
class Cfg:
    seed: int = 0
    name: str = 'x'
    inner: Inner = field(default_factory=Inner)


def kitchen_sink(
    src: Annotated[Path, 'input'],
    /,
    n: int = 3,
    ratio: float = 0.5,
    verbose: bool = False,
    tags: list[str] | None = None,
    mode: Literal['fast', 'slow'] = 'fast',
    color: Color = Color.RED,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {'src': src, 'n': n, 'ratio': ratio, 'verbose': verbose, 'tags': tags, 'mode': mode, 'color': color, 'extra': extra}


def test_scalar_types_and_positional_only() -> None:
    out = auto_cli(kitchen_sink, argv=['data.csv', '--n', '5', '--verbose', '--tags', 'a', 'b', '--mode', 'slow',
                                       '--color', 'BLUE', '--extra', '{"k": 1}'])
    assert out == {'src': Path('data.csv'), 'n': 5, 'ratio': 0.5, 'verbose': True, 'tags': ['a', 'b'],
                   'mode': 'slow', 'color': Color.BLUE, 'extra': {'k': 1}}


def test_bool_negation_and_defaults() -> None:
    out = auto_cli(kitchen_sink, argv=['f', '--no-verbose'])
    assert out['verbose'] is False and out['n'] == 3 and out['color'] is Color.RED


def test_invalid_choice_exits() -> None:
    with pytest.raises(SystemExit):
        auto_cli(kitchen_sink, argv=['f', '--mode', 'medium'])


def run_cfg(cfg: Cfg) -> Cfg:
    return cfg


def test_dataclass_flattened_flags() -> None:
    out = auto_cli(run_cfg, argv=['--cfg.seed', '7', '--cfg.inner.lr', '0.5', '--cfg.inner.layers', '3', '4'])
    assert out == Cfg(seed=7, name='x', inner=Inner(lr=0.5, layers=[3, 4]))


def test_config_file_flat_keys_map_to_single_dataclass(tmp_path: Path) -> None:
    cfg = tmp_path / 'c.toml'
    cfg.write_text('seed = 3\n[inner]\nlr = 0.9\n', encoding='utf-8')
    out = auto_cli(run_cfg, argv=['--from-config-cli', str(cfg), '--cfg.name', 'cli'])
    assert out == Cfg(seed=3, name='cli', inner=Inner(lr=0.9))


def test_config_unknown_key_rejected(tmp_path: Path) -> None:
    cfg = tmp_path / 'c.json'
    cfg.write_text(json.dumps({'cfg': {'seed': 1, 'bogus': 2}}), encoding='utf-8')
    with pytest.raises(UnknownConfigKeysError):
        auto_cli(run_cfg, argv=['--from-config-cli', str(cfg)])


def test_dry_run_prints_context(capsys: pytest.CaptureFixture[str]) -> None:
    assert auto_cli(kitchen_sink, argv=['f', '--n', '9', '--dry-run-cli']) is None
    ctx = json.loads(capsys.readouterr().out)
    assert ctx['target_name'] == 'kitchen_sink' and ctx['resolved_kwargs']['n'] == 9


def add(a: int, b: int = 1) -> int:
    """Add numbers."""
    return a + b


def neg(x: int) -> int:
    return -x


def test_function_list_subcommands() -> None:
    assert auto_cli([add, neg], argv=['add', '--a', '2', '--b', '3']) == 5
    assert auto_cli([add, neg], argv=['neg', '--x', '4']) == -4


class Calc:
    def __init__(self, base: int = 10) -> None:
        self.base = base

    def plus(self, x: int) -> int:
        return self.base + x

    @staticmethod
    def double(x: int) -> int:
        return 2 * x


def test_class_subcommands_with_init_args() -> None:
    assert auto_cli(Calc, argv=['--base', '5', 'plus', '--x', '1']) == 6
    assert auto_cli(Calc, argv=['double', '--x', '4']) == 8


class Recorder:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.ctx: RunContext | None = None

    def on_start(self, ctx: RunContext) -> None:
        self.events.append('start')
        self.ctx = ctx

    def on_success(self, ctx: RunContext, result: Any) -> None:
        self.events.append(f'success:{result}')

    def on_error(self, ctx: RunContext, exc: Exception) -> None:
        self.events.append(f'error:{exc}')


def boom(x: int = 0) -> None:
    raise ValueError('bad')


def test_hooks_success_and_error_paths() -> None:
    rec = Recorder()
    auto_cli(add, argv=['--a', '1'], hooks=[rec])
    assert rec.events == ['start', 'success:2']
    assert rec.ctx is not None and rec.ctx.status == 'success' and rec.ctx.resolved_kwargs == {'a': 1, 'b': 1}
    rec2 = Recorder()
    with pytest.raises(SystemExit) as exc_info:
        auto_cli(boom, argv=[], hooks=[rec2])
    assert exc_info.value.code == 1
    assert rec2.events == ['start', 'error:bad']


class Token:
    pass


def uses_injected(tok: Token, n: int = 1) -> tuple[Token, int]:
    return tok, n


def test_injected_param_not_exposed() -> None:
    t = Token()
    out = auto_cli(uses_injected, argv=['--n', '2'], injected={Token: lambda: t})
    assert out == (t, 2)
