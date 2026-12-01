"""Crash recovery tests exercise actual fsync and atomic directory renames."""
import importlib.util
from argparse import Namespace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cutover', ROOT / 'tools/pg17_cutover_candidate.py')
cutover = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cutover)


def make_cluster(path, major):
    (path / 'global').mkdir(parents=True)
    (path / 'base').mkdir()
    (path / 'pg_tblspc').mkdir()
    (path / 'pg_wal').mkdir()
    (path / 'PG_VERSION').write_text(f'{major}\n')
    (path / 'global/pg_control').write_text(f'control for {major}')
    (path / 'payload').write_text(f'preserve {major}')


@pytest.fixture
def setup_cutover(tmp_path):
    data = tmp_path / 'data'
    data.mkdir()
    make_cluster(data / 'postgres', 16)
    make_cluster(data / 'postgres17-staging', 17)
    bins = {}
    for major in (16, 17):
        directory = tmp_path / f'pg{major}'
        directory.mkdir()
        tool = directory / 'pg_controldata'
        tool.write_text(f'#!/bin/sh\necho "Database system identifier: {major}12345"\necho "Database cluster state: shut down"\n')
        tool.chmod(0o755)
        bins[major] = str(directory)
    def args(action):
        return Namespace(data_dir=str(data), pg16_bin=bins[16], pg17_bin=bins[17],
                         action=action, confirm_backup=True, confirm_data=True, confirm_isolation=True)
    return data, args


def test_explicit_confirmations_are_required_before_any_mutation(setup_cutover):
    data, args = setup_cutover
    for field in ('confirm_backup', 'confirm_data', 'confirm_isolation'):
        value = args('begin')
        setattr(value, field, False)
        with pytest.raises(cutover.Refused):
            cutover.run(value)
        assert not (data / 'postgres-migration').exists()
        assert (data / 'postgres/payload').read_text() == 'preserve 16'


@pytest.mark.parametrize('interrupt_after', [1, 2])
@pytest.mark.parametrize('recovery', ['resume', 'rollback'])
def test_interrupted_renames_can_resume_or_restore_without_deleting_data(setup_cutover, monkeypatch, interrupt_after, recovery):
    data, args = setup_cutover
    real = cutover.no_replace_rename
    calls = []
    def interrupted(source, target):
        real(source, target)
        calls.append(target)
        if len(calls) == interrupt_after:
            raise OSError('simulated power interruption')
    monkeypatch.setattr(cutover, 'no_replace_rename', interrupted)
    with pytest.raises(OSError):
        cutover.run(args('begin'))
    assert (data / 'postgres-migration/state.json').exists()
    monkeypatch.setattr(cutover, 'no_replace_rename', real)
    cutover.run(args(recovery))
    if recovery == 'resume':
        assert (data / 'postgres/payload').read_text() == 'preserve 17'
        assert (data / 'postgres16-preserved/payload').read_text() == 'preserve 16'
        assert (data / 'postgres-migration/state.json').exists()
        cutover.run(args('finish'))
        assert not (data / 'postgres-migration').exists()
    else:
        assert (data / 'postgres/payload').read_text() == 'preserve 16'
        assert (data / 'postgres17-staging/payload').read_text() == 'preserve 17'
        assert not (data / 'postgres-migration').exists()


def test_changed_control_file_forbids_rollback_and_finish(setup_cutover):
    data, args = setup_cutover
    cutover.run(args('begin'))
    (data / 'postgres/global/pg_control').write_text('changed after potential startup')
    for action in ('rollback', 'resume', 'finish'):
        with pytest.raises(cutover.Refused):
            cutover.run(args(action))
    assert (data / 'postgres-migration/state.json').exists()
    assert (data / 'postgres16-preserved/payload').read_text() == 'preserve 16'
    assert (data / 'postgres/payload').read_text() == 'preserve 17'


@pytest.mark.parametrize('interrupt_after', [1, 2])
def test_interrupted_rollback_can_be_retried(setup_cutover, monkeypatch, interrupt_after):
    data, args = setup_cutover
    cutover.run(args('begin'))
    real = cutover.no_replace_rename
    calls = []
    def interrupted(source, target):
        real(source, target)
        calls.append(target)
        if len(calls) == interrupt_after:
            raise OSError('simulated interruption during rollback')
    monkeypatch.setattr(cutover, 'no_replace_rename', interrupted)
    with pytest.raises(OSError):
        cutover.run(args('rollback'))
    assert (data / 'postgres-migration/state.json').exists()
    monkeypatch.setattr(cutover, 'no_replace_rename', real)
    cutover.run(args('rollback'))
    assert (data / 'postgres/payload').read_text() == 'preserve 16'
    assert (data / 'postgres17-staging/payload').read_text() == 'preserve 17'


def test_missing_or_corrupt_journal_and_running_cluster_fail_closed(setup_cutover):
    data, args = setup_cutover
    (data / 'postgres/postmaster.pid').write_text('1')
    with pytest.raises(cutover.Refused):
        cutover.run(args('begin'))
    (data / 'postgres/postmaster.pid').unlink()
    (data / 'postgres-migration').mkdir()
    for action in ('resume', 'rollback', 'finish'):
        with pytest.raises(cutover.Refused):
            cutover.run(args(action))
    (data / 'postgres-migration/state.json').write_text('{invalid')
    with pytest.raises(cutover.Refused):
        cutover.run(args('resume'))
    assert (data / 'postgres/payload').read_text() == 'preserve 16'
    assert (data / 'postgres17-staging/payload').read_text() == 'preserve 17'


def test_existing_preserved_data_is_not_replaced(setup_cutover):
    data, args = setup_cutover
    (data / 'postgres16-preserved').mkdir()
    with pytest.raises(cutover.Refused):
        cutover.run(args('begin'))
    assert (data / 'postgres/payload').read_text() == 'preserve 16'
    assert (data / 'postgres17-staging/payload').read_text() == 'preserve 17'
