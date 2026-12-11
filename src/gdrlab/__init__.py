"""gdrlab: run provenance, run comparison and data audits, on top of gdr's CLI binding, config and paths."""
from __future__ import annotations

from gdr.core.cli import InvalidEnumChoiceError, RunContext, UnresolvedAnnotationError, auto_cli
from gdr.core.config import (
    ConfigError,
    InvalidConfigValueError,
    UnknownConfigKeysError,
    UnsupportedConfigFormatError,
    coerce_dataclass,
    load_config_file,
)
from gdr.core.paths import (
    find_project_root,
    latest_artifact,
    latest_run_dir,
    list_runs,
    load_manifest,
    outputs_dir,
    workspace_path,
)
from gdr.core.repro import collect_environment, git_metadata, seed_everything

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
