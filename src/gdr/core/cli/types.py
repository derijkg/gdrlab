"""Annotation -> argparse type resolution, enum/bool/json parsing, JSON serialization default."""
from __future__ import annotations

import argparse
import dataclasses
import enum
import functools
import inspect
import json
import types
import typing
from collections.abc import Callable, Sequence
from collections.abc import Sequence as AbcSequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class InvalidEnumChoiceError(ValueError):
    pass


class UnresolvedAnnotationError(TypeError):
    pass


def json_default(obj: Any) -> Any:
    if isinstance(obj, enum.Enum):
        return obj.name
    if isinstance(obj, Path):
        return str(obj)
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    return str(obj)


def _parse_enum(cls: type[enum.Enum], val: Any) -> enum.Enum:
    if isinstance(val, cls):
        return val
    if isinstance(val, str):
        if val in cls.__members__:
            return cls[val]
        prefix = f'{cls.__name__}.'
        if val.startswith(prefix):
            member_name = val[len(prefix):]
            if member_name in cls.__members__:
                return cls[member_name]
    valid = ', '.join(cls.__members__.keys())
    raise InvalidEnumChoiceError(f'Invalid {cls.__name__} value {val!r}; expected one of [{valid}]')


@dataclass
class TypeSpec:
    converter: Callable[[str], Any]
    is_list: bool = False
    is_bool: bool = False
    choices: tuple[Any, ...] | None = None
    collection_type: type | None = None
    post_converter: Callable[[Any], Any] | None = None
    annotated_help: str | None = None


def _str_to_bool(val: str) -> bool:
    v = val.strip().lower()
    if v in ('1', 'true', 't', 'yes', 'y'):
        return True
    if v in ('0', 'false', 'f', 'no', 'n'):
        return False
    raise argparse.ArgumentTypeError(f"Invalid boolean value: '{val}'")


def _json_dict(val: str) -> dict[str, Any]:
    try:
        parsed = json.loads(val)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(f'Invalid JSON dict: {exc}') from exc
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError(f'Expected JSON object (dict), got {type(parsed).__name__}')
    return parsed


def format_type(annotation: Any) -> str:
    if annotation is inspect.Parameter.empty:
        return 'str'
    if isinstance(annotation, type):
        return annotation.__name__
    return str(annotation).replace('typing.', '')


def unwrap_annotated(annotation: Any) -> tuple[Any, str | None]:
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is typing.Annotated and args:
        inner, inner_help = unwrap_annotated(args[0])
        meta_str = next((m for m in args[1:] if isinstance(m, str)), None)
        return (inner, meta_str or inner_help)
    return (annotation, None)


def get_type_hints_safe(obj: Any) -> tuple[dict[str, Any], Exception | None]:
    target = obj.func if isinstance(obj, functools.partial) else obj
    try:
        return (typing.get_type_hints(target, include_extras=True), None)
    except Exception as exc:  # noqa: BLE001 - returned and reported by ensure_resolved_annotation
        return ({}, exc)


def ensure_resolved_annotation(annotation: Any, *, owner: str, hint_exc: Exception | None) -> Any:
    if isinstance(annotation, str):
        cause = f' ({type(hint_exc).__name__}: {hint_exc})' if hint_exc is not None else ''
        raise UnresolvedAnnotationError(
            f'Unresolved string annotation {annotation!r} on {owner}{cause}. '
            'Define referenced types at module scope when using `from __future__ import annotations`.'
        )
    return annotation


def resolve_type(annotation: Any) -> TypeSpec:
    if annotation is inspect.Parameter.empty:
        return TypeSpec(converter=str)
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is typing.Annotated and args:
        spec = resolve_type(args[0])
        meta_str = next((m for m in args[1:] if isinstance(m, str)), None)
        if meta_str and not spec.annotated_help:
            spec.annotated_help = meta_str
        return spec
    if origin is typing.Literal:
        base_type = type(args[0]) if args else str
        return TypeSpec(converter=base_type, choices=args)
    union_types = (typing.Union, getattr(types, 'UnionType', ()))
    if origin in union_types:
        non_none = [a for a in args if a is not type(None)]
        if non_none:
            return resolve_type(non_none[0])
        return TypeSpec(converter=str)
    if origin in (list, tuple, set, Sequence, AbcSequence):
        if origin is tuple and args and not (len(args) == 2 and args[1] is Ellipsis):
            if len(set(args)) > 1:
                raise TypeError(
                    f'Heterogeneous tuple annotation {annotation!r} is not supported; use tuple[T, ...] or list[T].'
                )
            elem_type = args[0]
        else:
            elem_type = args[0] if args else str
        elem_spec = resolve_type(elem_type)
        coll_type = origin if origin in (list, tuple, set) else list
        return TypeSpec(
            converter=elem_spec.converter,
            is_list=True,
            choices=elem_spec.choices,
            collection_type=coll_type,
            post_converter=elem_spec.post_converter,
        )
    if annotation is dict or origin is dict:
        return TypeSpec(converter=_json_dict)
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        names = tuple(e.name for e in annotation)
        return TypeSpec(
            converter=str,
            choices=names,
            post_converter=lambda v, cls=annotation: _parse_enum(cls, v),
        )
    if annotation is Path:
        return TypeSpec(
            converter=Path,
            post_converter=lambda v: Path(v) if isinstance(v, str) else v,
        )
    if annotation is bool:
        return TypeSpec(converter=_str_to_bool, is_bool=True)
    if annotation in (int, float, str):
        return TypeSpec(converter=annotation)
    return TypeSpec(converter=str)
