"""Bind function signatures and (nested) dataclasses to argparse parsers; rebuild call kwargs."""
from __future__ import annotations

import argparse
import dataclasses
import inspect
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ..config import ConfigError, UnknownConfigKeysError, dataclass_field_default, is_dataclass_type
from .types import TypeSpec, ensure_resolved_annotation, format_type, get_type_hints_safe, resolve_type, unwrap_annotated


@dataclass
class DataclassPlan:
    param_name: str
    cls: type[Any]
    leaf_paths: dict[str, tuple[str, ...]]
    sub_plans: dict[tuple[str, ...], type[Any]]


def safe_doc(target: Callable[..., Any], first_line_only: bool = False) -> str | None:
    doc = inspect.getdoc(target)
    if not doc:
        return None
    if first_line_only:
        doc = doc.splitlines()[0].strip()
    return doc.replace('%', '%%')


def _extract_param_docs(target: Callable[..., Any]) -> dict[str, str]:
    doc = inspect.getdoc(target)
    if not doc:
        return {}
    param_docs: dict[str, str] = {}
    in_args = False
    current_param: str | None = None
    arg_pattern = re.compile('^\\s{2,}(\\w+)(?:\\s*\\([^)]*\\))?\\s*:\\s*(.*)$')
    for line in doc.splitlines():
        stripped = line.strip()
        if re.match('^(Args|Arguments|Parameters)\\s*:\\s*$', stripped, re.IGNORECASE):
            in_args = True
            current_param = None
            continue
        if in_args:
            if stripped and not line.startswith((' ', '\t')):
                break
            match = arg_pattern.match(line)
            if match:
                current_param = str(match.group(1))
                param_docs[current_param] = match.group(2).strip()
            elif current_param and stripped:
                param_docs[current_param] = f'{param_docs[current_param]} {stripped}'.strip()
    return param_docs


def _is_injected_type(annotation: Any, injected: Mapping[type, Callable[[], Any]]) -> type | None:
    inner, _ = unwrap_annotated(annotation)
    if isinstance(inner, type) and inner in injected:
        return inner
    return None


def _add_leaf_argument(
    parser: argparse.ArgumentParser,
    *,
    cli_name: str,
    dest: str,
    annotation: Any,
    has_default: bool,
    default_val: Any,
    desc: str,
    positional: bool = False,
    positional_name: str = '',
    debug: bool = False,
) -> TypeSpec:
    spec = resolve_type(annotation)
    desc = (spec.annotated_help or desc).replace('%', '%%')
    if debug:
        print(f"[debug-cli] Param '{dest}': annotation={annotation}, default={default_val!r}, is_list={spec.is_list}")
    if spec.is_bool or (has_default and isinstance(default_val, bool)):
        bool_kwargs: dict[str, Any] = {
            'dest': dest,
            'action': argparse.BooleanOptionalAction,
            'help': desc,
        }
        if has_default:
            bool_kwargs['default'] = default_val
        else:
            bool_kwargs['required'] = True
            bool_kwargs['default'] = argparse.SUPPRESS
        parser.add_argument(f'--{cli_name}', **bool_kwargs)
        return spec
    kwargs: dict[str, Any] = {'type': spec.converter, 'default': default_val, 'help': desc}
    if spec.choices:
        kwargs['choices'] = spec.choices
    if spec.is_list:
        kwargs['nargs'] = '*' if has_default else '+'
    if positional:
        if not spec.is_list and has_default:
            kwargs['nargs'] = '?'
        parser.add_argument(positional_name, **kwargs)
    else:
        kwargs['dest'] = dest
        kwargs['required'] = not has_default
        parser.add_argument(f'--{cli_name}', **kwargs)
    return spec


def _bind_dataclass_fields(
    dc_cls: type[Any],
    parser: argparse.ArgumentParser,
    *,
    param_name: str,
    dest_prefix: str,
    cli_prefix: str,
    path_prefix: tuple[str, ...],
    default_instance: Any,
    has_default_instance: bool,
    config_mapping: Mapping[str, Any],
    specs: dict[str, TypeSpec],
    plan: DataclassPlan,
    debug: bool,
) -> None:
    hints, hint_exc = get_type_hints_safe(dc_cls)
    for f in dataclasses.fields(dc_cls):
        if not f.init:
            continue
        f_ann = ensure_resolved_annotation(
            hints.get(f.name, f.type),
            owner=f'{dc_cls.__name__}.{f.name}',
            hint_exc=hint_exc,
        )
        inner_ann, _ = unwrap_annotated(f_ann)
        cur_path = (*path_prefix, f.name)
        f_cli = f"{cli_prefix}.{f.name.replace('_', '-')}"
        f_dest = f'{dest_prefix}.{f.name}'
        if has_default_instance and default_instance is not None:
            has_f_def = True
            f_def_val = getattr(default_instance, f.name)
        else:
            has_f_def, f_def_val = dataclass_field_default(f)
        cfg_val = config_mapping.get(f.name) if isinstance(config_mapping, Mapping) else None
        if is_dataclass_type(inner_ann):
            plan.sub_plans[cur_path] = inner_ann
            if cfg_val is not None and not isinstance(cfg_val, Mapping):
                raise ConfigError(
                    f'Invalid config value for {dest_prefix}.{f.name}: expected mapping/object, got {type(cfg_val).__name__}.'
                )
            nested_cfg = cfg_val if isinstance(cfg_val, Mapping) else {}
            _bind_dataclass_fields(
                inner_ann,
                parser,
                param_name=param_name,
                dest_prefix=f_dest,
                cli_prefix=f_cli,
                path_prefix=cur_path,
                default_instance=f_def_val,
                has_default_instance=has_f_def,
                config_mapping=nested_cfg,
                specs=specs,
                plan=plan,
                debug=debug,
            )
            continue
        has_override = isinstance(config_mapping, Mapping) and f.name in config_mapping
        final_has_def = has_f_def or has_override
        final_def = cfg_val if has_override else f_def_val if has_f_def else None
        desc = f'{f.name} (type: {format_type(f_ann)})'
        specs[f_dest] = _add_leaf_argument(
            parser,
            cli_name=f_cli,
            dest=f_dest,
            annotation=f_ann,
            has_default=final_has_def,
            default_val=final_def,
            desc=desc,
            debug=debug,
        )
        plan.leaf_paths[f_dest] = cur_path


def _collect_valid_dc_tree(dc_cls: type[Any]) -> dict[str, Any]:
    hints, hint_exc = get_type_hints_safe(dc_cls)
    tree: dict[str, Any] = {}
    for f in dataclasses.fields(dc_cls):
        if not f.init:
            continue
        f_ann = ensure_resolved_annotation(
            hints.get(f.name, f.type),
            owner=f'{dc_cls.__name__}.{f.name}',
            hint_exc=hint_exc,
        )
        inner_ann, _ = unwrap_annotated(f_ann)
        if is_dataclass_type(inner_ann):
            tree[f.name] = _collect_valid_dc_tree(inner_ann)
        else:
            tree[f.name] = None
    return tree


def validate_config_against_schema(
    config_defaults: Mapping[str, Any],
    valid_schema: Mapping[str, Any],
    *,
    source: str,
) -> None:
    if not config_defaults:
        return
    unknown = sorted(set(config_defaults.keys()) - set(valid_schema.keys()))
    if unknown:
        raise UnknownConfigKeysError(
            f'Unknown config key(s) in {source}: {unknown}. Valid keys: {sorted(valid_schema.keys())}'
        )
    for k, v in config_defaults.items():
        sub_schema = valid_schema[k]
        if isinstance(sub_schema, dict):
            if not isinstance(v, Mapping):
                raise ConfigError(
                    f'Invalid config value for {source}.{k}: expected mapping/object, got {type(v).__name__}.'
                )
            validate_config_against_schema(v, sub_schema, source=f'{source}.{k}')


def resolve_config_for_target(
    raw_config: Mapping[str, Any],
    dc_param_names: list[str],
    valid_schema: Mapping[str, Any],
) -> dict[str, Any]:
    if not raw_config:
        return {}
    if len(dc_param_names) == 1:
        dc_name = dc_param_names[0]
        if dc_name not in raw_config:
            dc_schema = valid_schema.get(dc_name)
            if isinstance(dc_schema, dict) and any(k in dc_schema for k in raw_config):
                return {dc_name: dict(raw_config)}
    return dict(raw_config)


def bind_signature(
    target: Callable[..., Any],
    parser: argparse.ArgumentParser,
    *,
    skip_first_param: bool = False,
    dest_prefix: str = '',
    config_defaults: dict[str, Any] | None = None,
    injected: Mapping[type, Callable[[], Any]] | None = None,
    debug: bool = False,
) -> tuple[dict[str, TypeSpec], dict[str, DataclassPlan], dict[str, type], dict[str, Any], list[str]]:
    sig = inspect.signature(target)
    type_hints, hint_exc = get_type_hints_safe(target)
    param_docs = _extract_param_docs(target)
    specs: dict[str, TypeSpec] = {}
    dc_plans: dict[str, DataclassPlan] = {}
    injected_params: dict[str, type] = {}
    valid_schema: dict[str, Any] = {}
    dc_param_names: list[str] = []
    raw_cfg = config_defaults or {}
    injected_map = injected or {}
    target_label = getattr(target, '__qualname__', getattr(target, '__name__', 'callable'))
    params = list(sig.parameters.items())
    if skip_first_param and params:
        params = params[1:]
    resolved_annotations: dict[str, Any] = {}
    for name, param in params:
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        annotation = ensure_resolved_annotation(
            type_hints.get(name, param.annotation),
            owner=f'{target_label}({name})',
            hint_exc=hint_exc,
        )
        resolved_annotations[name] = annotation
        inj_type = _is_injected_type(annotation, injected_map)
        if inj_type is not None:
            injected_params[name] = inj_type
            continue
        inner_ann, _ = unwrap_annotated(annotation)
        if is_dataclass_type(inner_ann):
            dc_param_names.append(name)
            valid_schema[name] = _collect_valid_dc_tree(inner_ann)
        else:
            valid_schema[name] = None
    resolved_cfg = resolve_config_for_target(raw_cfg, dc_param_names, valid_schema)
    for name, param in params:
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        if name in injected_params:
            continue
        annotation = resolved_annotations[name]
        inner_ann, _ = unwrap_annotated(annotation)
        dest = f'{dest_prefix}{name}'
        cli_name = name.replace('_', '-')
        if is_dataclass_type(inner_ann):
            plan = DataclassPlan(param_name=name, cls=inner_ann, leaf_paths={}, sub_plans={})
            has_dc_def = param.default is not inspect.Parameter.empty
            dc_def_inst = param.default if has_dc_def else None
            cfg_entry = resolved_cfg.get(name)
            if cfg_entry is not None and not isinstance(cfg_entry, Mapping):
                raise ConfigError(
                    f'Invalid config value for {name}: expected mapping/object, got {type(cfg_entry).__name__}.'
                )
            nested_cfg = cfg_entry if isinstance(cfg_entry, Mapping) else {}
            _bind_dataclass_fields(
                inner_ann,
                parser,
                param_name=name,
                dest_prefix=dest,
                cli_prefix=cli_name,
                path_prefix=(),
                default_instance=dc_def_inst,
                has_default_instance=has_dc_def,
                config_mapping=nested_cfg,
                specs=specs,
                plan=plan,
                debug=debug,
            )
            dc_plans[dest] = plan
            continue
        has_config_override = name in resolved_cfg
        has_default = param.default is not inspect.Parameter.empty or has_config_override
        default_val = (
            resolved_cfg[name]
            if has_config_override
            else param.default
            if param.default is not inspect.Parameter.empty
            else None
        )
        desc = param_docs.get(name) or f'{name} (type: {format_type(annotation)})'
        specs[dest] = _add_leaf_argument(
            parser,
            cli_name=cli_name,
            dest=dest,
            annotation=annotation,
            has_default=has_default,
            default_val=default_val,
            desc=desc,
            positional=param.kind == inspect.Parameter.POSITIONAL_ONLY,
            positional_name=name,
            debug=debug,
        )
    return (specs, dc_plans, injected_params, valid_schema, dc_param_names)


def apply_post_conversions(kwargs: dict[str, Any], specs: dict[str, TypeSpec]) -> dict[str, Any]:
    converted: dict[str, Any] = {}
    for key, val in kwargs.items():
        spec = specs.get(key)
        if spec is None or val is None:
            converted[key] = val
            continue
        if spec.is_list and isinstance(val, (list, tuple, set)):
            items = [spec.post_converter(x) if spec.post_converter else x for x in val]
            coll = spec.collection_type or list
            converted[key] = coll(items)
        elif spec.post_converter is not None:
            converted[key] = spec.post_converter(val)
        else:
            converted[key] = val
    return converted


def _build_dataclass(
    cls: type[Any],
    data: dict[str, Any],
    prefix: tuple[str, ...],
    sub_plans: dict[tuple[str, ...], type[Any]],
) -> Any:
    built: dict[str, Any] = {}
    for key, val in data.items():
        sub_path = (*prefix, key)
        if sub_path in sub_plans and isinstance(val, dict):
            built[key] = _build_dataclass(sub_plans[sub_path], val, sub_path, sub_plans)
        else:
            built[key] = val
    return cls(**built)


def reconstruct_dataclasses(
    kwargs: dict[str, Any],
    dc_plans: dict[str, DataclassPlan],
    *,
    prefix_strip: str = '',
) -> dict[str, Any]:
    result = dict(kwargs)
    for plan_dest, plan in dc_plans.items():
        nested: dict[str, Any] = {}
        for leaf_dest, path in plan.leaf_paths.items():
            key = leaf_dest[len(prefix_strip):] if prefix_strip and leaf_dest.startswith(prefix_strip) else leaf_dest
            val = result.pop(key)
            cur = nested
            for part in path[:-1]:
                cur = cur.setdefault(part, {})
            cur[path[-1]] = val

        out_key = (
            plan_dest[len(prefix_strip):]
            if prefix_strip and plan_dest.startswith(prefix_strip)
            else plan_dest
        )
        result[out_key] = _build_dataclass(plan.cls, nested, (), plan.sub_plans)
    return result
