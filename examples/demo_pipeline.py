from __future__ import annotations

import enum
import json
import logging
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

from gdrlab import RunSession, latest_artifact, run_cli, run_path, seed_everything

# Standard module logger: automatically captured into <run_dir>/<name>.log by RunSession
log = logging.getLogger(__name__)


class RunMode(enum.Enum):
    FAST = 'fast'
    ACCURATE = 'accurate'


@dataclass
class ModelConfig:
    hidden_size: int = 128
    dropout: float = 0.1
    mode: RunMode = RunMode.FAST


@dataclass
class TrainConfig:
    seed: int = 42
    epochs: int = 3
    lr: float = 1e-3
    data_path: Path | None = None
    model: ModelConfig = field(default_factory=ModelConfig)


def _helper_that_uses_context_path(payload: dict[str, object]) -> Path:
    """Demonstrates run_path() + module logging deep inside helper code without threading `run`."""
    ckpt_file = run_path('checkpoints', 'model.json')
    ckpt_file.write_text(json.dumps(payload, indent=2), encoding='utf-8')
    log.info('Helper wrote checkpoint to %s', ckpt_file)
    return ckpt_file


def prepare(
    run: RunSession,
    n_samples: Annotated[int, 'Number of synthetic rows to generate'] = 200,
    seed: int = 42,
) -> None:
    """Generate a synthetic dataset and register it as a workspace artifact."""
    seed_info = seed_everything(seed)
    log.info('Seeded targets: %s', seed_info['targets'])

    with run.step('generate_data'):
        rows = [{'id': i, 'x': round(random.random(), 4), 'label': i % 2} for i in range(n_samples)]
        out_file = run.path('data', 'dataset.json')
        out_file.write_text(json.dumps(rows, indent=2), encoding='utf-8')

    run.register_artifact('dataset', out_file)
    run.record_metrics('prepare', {'n_samples': n_samples})
    log.info('Prepared %d samples -> %s', n_samples, out_file)


def train(run: RunSession, cfg: TrainConfig) -> None:
    """Train on the latest prepared dataset using a nested dataclass config."""
    seed_everything(cfg.seed)
    data_file = cfg.data_path or latest_artifact('prepare', 'dataset')
    rows = json.loads(data_file.read_text(encoding='utf-8'))
    log.info(
        'Training on %d rows from %s (mode=%s, hidden=%d, lr=%g)',
        len(rows),
        data_file,
        cfg.model.mode.name,
        cfg.model.hidden_size,
        cfg.lr,
    )

    loss = 1.0
    with run.step('fit'):
        for epoch in range(1, cfg.epochs + 1):
            decay = 0.65 if cfg.model.mode is RunMode.ACCURATE else 0.8
            loss = round(loss * decay + random.uniform(0.0, 0.03), 4)
            log.info('Epoch %d/%d -> loss=%.4f', epoch, cfg.epochs, loss)
            run.record_metrics('train', {'last_epoch': epoch, 'loss': loss})

    ckpt = _helper_that_uses_context_path(
        {
            'hidden_size': cfg.model.hidden_size,
            'mode': cfg.model.mode.name,
            'final_loss': loss,
            'trained_rows': len(rows),
        }
    )
    run.register_artifact('checkpoint', ckpt)


def evaluate(
    run: RunSession,
    checkpoint: Annotated[Path | None, 'Optional explicit checkpoint path'] = None,
) -> None:
    """Evaluate the latest (or given) trained checkpoint."""
    ckpt_file = checkpoint or latest_artifact('train', 'checkpoint')
    ckpt = json.loads(ckpt_file.read_text(encoding='utf-8'))
    log.info('Evaluating checkpoint %s (final_loss=%s)', ckpt_file, ckpt['final_loss'])

    with run.step('score'):
        score = round(max(0.0, 1.0 - float(ckpt['final_loss'])), 4)
        run.record_metrics('eval', {'score': score, 'mode': ckpt['mode']})
        report_file = run.path('eval_report.json')
        report_file.write_text(json.dumps({'score': score, 'checkpoint': str(ckpt_file)}, indent=2), encoding='utf-8')
        run.register_artifact('report', report_file)


if __name__ == '__main__':
    run_cli([prepare, train, evaluate])