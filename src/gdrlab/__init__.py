"""gdrlab: run provenance, run comparison, data audits and tabular cleaning for research code."""
from __future__ import annotations

from gdrlab.core.cli import CliHook, InvalidEnumChoiceError, RunContext, UnresolvedAnnotationError, auto_cli, json_default
from gdrlab.core.config import (
    ConfigError,
    InvalidConfigValueError,
    UnknownConfigKeysError,
    UnsupportedConfigFormatError,
    coerce_dataclass,
    load_config_file,
)
from gdrlab.core.paths import (
    find_project_root,
    latest_artifact,
    latest_run_dir,
    list_runs,
    load_manifest,
    outputs_dir,
    workspace_path,
)
from gdrlab.core.repro import collect_environment, git_metadata, seed_everything

from .logger import get_logger
from .workflow import (
    NoActiveRunError,
    RunManifest,
    RunSession,
    SessionHook,
    active_session,
    current_run,
    run_cli,
    run_path,
)

__all__ = [
    'CliHook',
    'ConfigError',
    'InvalidConfigValueError',
    'InvalidEnumChoiceError',
    'NoActiveRunError',
    'RunContext',
    'RunManifest',
    'RunSession',
    'SessionHook',
    'UnknownConfigKeysError',
    'UnresolvedAnnotationError',
    'UnsupportedConfigFormatError',
    'active_session',
    'auto_cli',
    'coerce_dataclass',
    'collect_environment',
    'current_run',
    'find_project_root',
    'get_logger',
    'git_metadata',
    'json_default',
    'latest_artifact',
    'latest_run_dir',
    'list_runs',
    'load_config_file',
    'load_manifest',
    'outputs_dir',
    'run_cli',
    'run_path',
    'seed_everything',
    'workspace_path',
]
