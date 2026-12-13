"""auto_cli: target discovery (function, list, class, instance), hooks, execution."""
from __future__ import annotations

import argparse
import functools
import inspect
import json
import shlex
import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, TypeGuard, runtime_checkable

from ..config import load_config_file
from ..repro import git_metadata as _git_metadata
from .binding import (
    DataclassPlan,
    apply_post_conversions,
    bind_signature,
    reconstruct_dataclasses,
    resolve_config_for_target,
    safe_doc,
    validate_config_against_schema,
)
from .types import TypeSpec, json_default


@dataclass
class RunContext:
    target_name: str
    argv: list[str]
    resolved_kwargs: dict[str, Any]
    command_str: str
    started_at: str
    exec_argv: list[str] = field(default_factory=list)
    git_commit: str | None = None
    git_dirty: bool | None = None
    duration_s: float | None = None
    status: str = 'running'
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class CliHook(Protocol):
    def on_start(self, ctx: RunContext) -> None:
        ...

    def on_success(self, ctx: RunContext, result: Any) -> None:
        ...

    def on_error(self, ctx: RunContext, exc: Exception) -> None:
        ...


def _is_single_callable(target: Any) -> TypeGuard[Callable[..., Any]]:
    return inspect.isfunction(target) or inspect.ismethod(target) or isinstance(target, functools.partial)


def _extract_class_entries(cls: type) -> list[tuple[str, Callable[..., Any], str]]:
    entries: list[tuple[str, Callable[..., Any], str]] = []
    for name in dir(cls):
        if name.startswith('_'):
            continue
        try:
            static_attr = inspect.getattr_static(cls, name)
        except AttributeError:
            continue
        if isinstance(static_attr, staticmethod):
            entries.append((name, getattr(cls, name), 'static'))
        elif isinstance(static_attr, classmethod):
            entries.append((name, getattr(cls, name), 'classmethod'))
        elif inspect.isfunction(static_attr):
            entries.append((name, static_attr, 'instance'))
    return entries


def _extract_instance_entries(obj: Any) -> list[tuple[str, Callable[..., Any]]]:
    entries: list[tuple[str, Callable[..., Any]]] = []
    cls = type(obj)
    for name in dir(obj):
        if name.startswith('_'):
            continue
        try:
            static_attr = inspect.getattr_static(cls, name)
        except AttributeError:
            continue
        if isinstance(static_attr, (staticmethod, classmethod)) or inspect.isfunction(static_attr):
            attr = getattr(obj, name)
            if callable(attr):
                entries.append((name, attr))
    return entries


def _preparse_meta_flags(raw_args: list[str]) -> tuple[bool, bool, dict[str, Any], str | None, list[str]]:
    meta = argparse.ArgumentParser(add_help=False)
    meta.add_argument('--debug-cli', action='store_true')
    meta.add_argument('--dry-run-cli', action='store_true')
    meta.add_argument('--from-config-cli', type=Path, default=None)
    known, remaining = meta.parse_known_args(raw_args)
    config_defaults: dict[str, Any] = {}
    config_source: str | None = None
    if known.from_config_cli is not None:
        config_source = str(known.from_config_cli)
        config_defaults = load_config_file(known.from_config_cli)
    return (known.debug_cli, known.dry_run_cli, config_defaults, config_source, remaining)


def _build_exec_argv(prog: str | None, raw_args: list[str]) -> list[str]:
    argv0 = sys.argv[0] if sys.argv else ''
    if argv0:
        argv0_path = Path(argv0)
        if argv0_path.exists():
            resolved = str(argv0_path.resolve())
            if argv0_path.suffix.lower() == '.py':
                return [sys.executable, resolved, *raw_args]
            return [resolved, *raw_args]
    if prog:
        found = shutil.which(prog)
        return [found or prog, *raw_args]
    return [sys.executable, argv0 or 'cli', *raw_args]


def _split_call_args(
    fn: Callable[..., Any],
    kwargs: dict[str, Any],
    *,
    skip_first: bool = False,
) -> tuple[list[Any], dict[str, Any]]:
    sig = inspect.signature(fn)
    pos_args: list[Any] = []
    rem_kwargs = dict(kwargs)
    params = list(sig.parameters.values())
    if skip_first and params:
        params = params[1:]
    for param in params:
        if param.kind == inspect.Parameter.POSITIONAL_ONLY and param.name in rem_kwargs:
            pos_args.append(rem_kwargs.pop(param.name))
    return (pos_args, rem_kwargs)


def _callable_name(fn: Any) -> str:
    return getattr(fn, '__name__', getattr(getattr(fn, 'func', None), '__name__', 'command'))


def auto_cli(
    targets: Callable[..., Any] | Sequence[Callable[..., Any]] | type | Any,
    prog: str | None = None,
    argv: Sequence[str] | None = None,
    debug: bool = False,
    hooks: Sequence[CliHook] = (),
    injected: Mapping[type, Callable[[], Any]] | None = None,
) -> Any:
    raw_args = list(argv if argv is not None else sys.argv[1:])
    debug_flag, dry_run, config_defaults, config_source, parse_args_list = _preparse_meta_flags(raw_args)
    debug_mode = debug or debug_flag
    injected_map = dict(injected or {})

    parser = argparse.ArgumentParser(prog=prog, formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument(
        '--debug-cli',
        dest='__cli_debug__',
        action='store_true',
        help='Print diagnostic CLI metadata and full tracebacks',
    )
    parser.add_argument(
        '--dry-run-cli',
        dest='__cli_dry_run__',
        action='store_true',
        help='Print resolved parameters as JSON without executing',
    )
    parser.add_argument(
        '--from-config-cli',
        dest='__cli_from_config__',
        type=Path,
        default=None,
        help='Load parameter defaults from a TOML, JSON, YAML, or manifest.json file',
    )

    init_specs: dict[str, TypeSpec] = {}
    init_dc_plans: dict[str, DataclassPlan] = {}
    init_injected: dict[str, type] = {}
    init_schema: dict[str, Any] = {}
    init_dc_names: list[str] = []
    init_prefix = '__cli_init__'

    def _bind_target(
        target_parser: argparse.ArgumentParser,
        fn: Callable[..., Any],
        name: str,
        *,
        skip_first: bool = False,
        kind: str = 'direct',
        owner_cls: type | None = None,
    ) -> None:
        specs, dc_plans, inj_params, schema, dc_names = bind_signature(
            fn,
            target_parser,
            skip_first_param=skip_first,
            config_defaults=config_defaults,
            injected=injected_map,
            debug=debug_mode,
        )
        target_parser.set_defaults(
            __cli_func__=fn,
            __cli_target_name__=name,
            __cli_specs__=specs,
            __cli_dc_plans__=dc_plans,
            __cli_injected__=inj_params,
            __cli_schema__=schema,
            __cli_dc_names__=dc_names,
            __cli_kind__=kind,
            __cli_owner_cls__=owner_cls,
        )

    def _add_subcommand(
        subparsers: Any,
        name: str,
        fn: Callable[..., Any],
        *,
        skip_first: bool = False,
        kind: str = 'direct',
        owner_cls: type | None = None,
    ) -> None:
        sub = subparsers.add_parser(
            name.replace('_', '-'),
            description=safe_doc(fn, first_line_only=False),
            help=safe_doc(fn, first_line_only=True),
            formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        )
        _bind_target(sub, fn, name, skip_first=skip_first, kind=kind, owner_cls=owner_cls)

    def _bind_root(fn: Callable[..., Any], name: str) -> None:
        fn_doc = safe_doc(fn, first_line_only=False)
        if fn_doc:
            parser.description = fn_doc
        _bind_target(parser, fn, name)

    if _is_single_callable(targets):
        _bind_root(targets, _callable_name(targets))
    elif inspect.isclass(targets):
        entries = _extract_class_entries(targets)
        if not entries:
            raise ValueError(f"Class '{targets.__name__}' has no public methods to expose.")
        if targets.__init__ is not object.__init__:
            init_specs, init_dc_plans, init_injected, init_schema, init_dc_names = bind_signature(
                targets.__init__,
                parser,
                skip_first_param=True,
                dest_prefix=init_prefix,
                config_defaults=config_defaults,
                injected=injected_map,
                debug=debug_mode,
            )
        subparsers = parser.add_subparsers(dest='__cli_command__', required=True)
        for name, fn, kind in entries:
            _add_subcommand(
                subparsers,
                name,
                fn,
                skip_first=kind == 'instance',
                kind=kind,
                owner_cls=targets,
            )
    elif isinstance(targets, (list, tuple)):
        if not targets or not all(_is_single_callable(fn) for fn in targets):
            raise TypeError('Sequence passed to auto_cli must be a non-empty list/tuple of callables.')
        subparsers = parser.add_subparsers(dest='__cli_command__', required=True)
        for fn in targets:
            _add_subcommand(subparsers, _callable_name(fn), fn)
    elif not isinstance(targets, (str, bytes, int, float, bool, dict)):
        entries = _extract_instance_entries(targets)
        if entries:
            subparsers = parser.add_subparsers(dest='__cli_command__', required=True)
            for name, fn in entries:
                _add_subcommand(subparsers, name, fn)
        elif callable(targets):
            _bind_root(targets, type(targets).__name__)
        else:
            raise TypeError(f"Object of type '{type(targets).__name__}' has no public methods and is not callable.")
    else:
        raise TypeError(f'Unsupported target type for auto_cli: {type(targets).__name__}')

    parsed = parser.parse_args(parse_args_list)
    raw_ns = vars(parsed).copy()
    target_func: Callable[..., Any] = raw_ns.pop('__cli_func__')
    target_name: str = raw_ns.pop('__cli_target_name__')
    specs = raw_ns.pop('__cli_specs__')
    dc_plans: dict[str, DataclassPlan] = raw_ns.pop('__cli_dc_plans__')
    injected_params: dict[str, type] = raw_ns.pop('__cli_injected__')
    method_schema: dict[str, Any] = raw_ns.pop('__cli_schema__')
    dc_names: list[str] = raw_ns.pop('__cli_dc_names__')
    call_kind: str = raw_ns.pop('__cli_kind__')
    owner_cls: type | None = raw_ns.pop('__cli_owner_cls__')
    raw_ns.pop('__cli_command__', None)
    raw_ns.pop('__cli_debug__', None)
    raw_ns.pop('__cli_dry_run__', None)
    raw_ns.pop('__cli_from_config__', None)

    if config_defaults and config_source is not None:
        combined_schema = {**init_schema, **method_schema}
        combined_dc_names = list(dict.fromkeys([*init_dc_names, *dc_names]))
        resolved_for_check = resolve_config_for_target(config_defaults, combined_dc_names, combined_schema)
        validate_config_against_schema(resolved_for_check, combined_schema, source=config_source)

    raw_init_kwargs = {
        k[len(init_prefix):]: raw_ns.pop(k)
        for k in list(raw_ns.keys())
        if k.startswith(init_prefix)
    }
    init_kwargs = apply_post_conversions(
        {f'{init_prefix}{k}': v for k, v in raw_init_kwargs.items()},
        init_specs,
    )
    init_kwargs = {k[len(init_prefix):]: v for k, v in init_kwargs.items()}
    init_kwargs = reconstruct_dataclasses(init_kwargs, init_dc_plans, prefix_strip=init_prefix)

    method_kwargs = apply_post_conversions(raw_ns, specs)
    method_kwargs = reconstruct_dataclasses(method_kwargs, dc_plans)
    resolved_all = {**init_kwargs, **method_kwargs} if init_kwargs else method_kwargs

    # Two git calls (~50 ms): only for consumers of the context (hooks such as run provenance, --dry-run-cli).
    git_sha, git_dirty = _git_metadata() if hooks or dry_run else (None, None)
    exec_argv = _build_exec_argv(prog, raw_args)
    ctx = RunContext(
        target_name=target_name,
        argv=raw_args,
        resolved_kwargs=resolved_all,
        command_str=shlex.join(exec_argv),
        started_at=datetime.now(timezone.utc).isoformat(),
        exec_argv=exec_argv,
        git_commit=git_sha,
        git_dirty=git_dirty,
    )
    if dry_run:
        print(json.dumps(asdict(ctx), indent=2, default=json_default))
        return None
    if debug_mode:
        print(f"[debug-cli] Invoking '{target_name}' ({call_kind}) with: {resolved_all}")

    t0 = time.perf_counter()
    started_hooks: list[CliHook] = []

    def _finish_error_hooks(exc_obj: Exception) -> None:
        for hook in reversed(started_hooks):
            try:
                hook.on_error(ctx, exc_obj)
            except Exception as hook_exc:  # noqa: BLE001 - one failing hook must not mask the original error
                print(f'Warning: CliHook.on_error failed: {hook_exc}', file=sys.stderr)

    try:
        for hook in hooks:
            hook.on_start(ctx)
            started_hooks.append(hook)

        call_kwargs = dict(method_kwargs)
        for p_name, p_type in injected_params.items():
            call_kwargs[p_name] = injected_map[p_type]()

        if call_kind == 'instance' and owner_cls is not None:
            init_call_kwargs = dict(init_kwargs)
            for p_name, p_type in init_injected.items():
                init_call_kwargs[p_name] = injected_map[p_type]()
            init_pos, init_kw = _split_call_args(owner_cls.__init__, init_call_kwargs, skip_first=True)
            instance = owner_cls(*init_pos, **init_kw)
            bound_method = getattr(instance, target_name)
            m_pos, m_kw = _split_call_args(bound_method, call_kwargs)
            result = bound_method(*m_pos, **m_kw)
        else:
            f_pos, f_kw = _split_call_args(target_func, call_kwargs)
            result = target_func(*f_pos, **f_kw)

        ctx.duration_s = round(time.perf_counter() - t0, 4)
        ctx.status = 'success'
        for hook in started_hooks:
            hook.on_success(ctx, result)
        return result
    except Exception as exc:
        ctx.duration_s = round(time.perf_counter() - t0, 4)
        ctx.status = 'error'
        ctx.error = f'{type(exc).__name__}: {exc}'
        _finish_error_hooks(exc)
        if debug_mode:
            print(f"[debug-cli] Execution error in '{target_name}':", file=sys.stderr)
            raise
        print(f'Error: {exc}', file=sys.stderr)
        sys.exit(1)
    except BaseException as base_exc:
        ctx.duration_s = round(time.perf_counter() - t0, 4)
        if isinstance(base_exc, SystemExit) and base_exc.code in (None, 0):
            ctx.status = 'success'
            for hook in started_hooks:
                hook.on_success(ctx, None)
            raise
        ctx.status = 'error'
        ctx.error = f'{type(base_exc).__name__}: {base_exc}'
        _finish_error_hooks(RuntimeError(ctx.error))
        raise
