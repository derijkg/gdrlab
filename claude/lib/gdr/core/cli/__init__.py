"""Signature-driven CLI builder: `auto_cli(fn | [fns] | Class | instance)`."""
from __future__ import annotations

from .dispatch import CliHook, RunContext, auto_cli
from .types import InvalidEnumChoiceError, UnresolvedAnnotationError, json_default

__all__ = ['CliHook', 'InvalidEnumChoiceError', 'RunContext', 'UnresolvedAnnotationError', 'auto_cli', 'json_default']
