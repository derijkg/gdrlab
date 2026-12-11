from __future__ import annotations

from pathlib import Path

import pytest

from gdrlab import RunSession, current_run, latest_artifact, latest_run_dir, list_runs, load_manifest, run_cli


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv('GDR_ROOT', str(tmp_path))
    return tmp_path


def test_run_session_manifest_steps_artifacts(project: Path) -> None:
    out: Path | None = None
    with RunSession('job', params={'p': 1}, skip_git=True, skip_env=True, console=False) as run:
        assert current_run() is run
        with run.step('work'):
            out = run.path('res.txt')
            out.write_text('ok', encoding='utf-8')
            run.register_artifact('res', out)
            run.record_metrics('m', {'acc': 0.9})
    manifest = load_manifest(run.out_dir)
    assert manifest['status'] == 'success' and manifest['resolved_kwargs'] == {'p': 1}
    assert manifest['steps'][0]['name'] == 'work' and manifest['steps'][0]['status'] == 'success'
    assert manifest['metrics'] == {'m': {'acc': 0.9}}
    assert list_runs('job') == [run.out_dir]
    assert latest_run_dir('job') == run.out_dir
    assert out is not None and latest_artifact('job', 'res') == out.resolve()
    assert (run.out_dir / 'job.log').is_file()


def test_run_session_records_error(project: Path) -> None:
    with pytest.raises(RuntimeError), RunSession('bad', skip_git=True, skip_env=True, console=False) as run:
        raise RuntimeError('kaput')
    manifest = load_manifest(run.out_dir)
    assert manifest['status'] == 'error' and 'kaput' in manifest['error']


def pipeline(run: RunSession, n: int = 2) -> int:
    run.record_metrics('out', {'n': n})
    return n * 2


def test_run_cli_creates_session_and_injects(project: Path) -> None:
    assert run_cli(pipeline, argv=['--n', '4']) == 8
    run_dir = latest_run_dir('pipeline')
    assert run_dir is not None
    manifest = load_manifest(run_dir)
    assert manifest['status'] == 'success' and manifest['metrics'] == {'out': {'n': 4}}
    assert manifest['resolved_kwargs'] == {'n': 4}
