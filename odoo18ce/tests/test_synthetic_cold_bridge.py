"""Exercise the real archive/preflight/extractor with tiny synthetic files, no PG."""
from pathlib import Path

import pytest

import synthetic_cold_bridge as bridge
import synthetic_odoo_migration as odoo


@pytest.fixture
def lab(tmp_path):
    data = tmp_path / 'data'
    cluster = data / 'postgres'
    for name in ('global', 'base', 'pg_wal', 'pg_tblspc'):
        (cluster / name).mkdir(parents=True, mode=0o700)
    cluster.chmod(0o700)
    (cluster / 'PG_VERSION').write_text('16\n')
    (cluster / 'global/pg_control').write_bytes(b'synthetic control')
    for path in (cluster / 'PG_VERSION', cluster / 'global/pg_control'):
        path.chmod(0o600)
    source = tmp_path / 'seed-odoo'
    attachment = source / 'filestore' / odoo.DB / odoo.STORE_FNAME
    attachment.parent.mkdir(parents=True)
    attachment.write_bytes(odoo.CONTENT)
    bindir = tmp_path / 'fake-pg-bin'
    bindir.mkdir()
    control = bindir / 'pg_controldata'
    control.write_text("#!/bin/sh\nprintf 'Database cluster state: shut down\\nDatabase system identifier: 12345\\n'\n")
    control.chmod(0o700)
    return tmp_path, data, source, bindir


def test_cold_archive_restores_independent_cluster_and_odoo_attachment(lab):
    root, data, source, bindir = lab
    result = bridge.make_restored_copy(root, data, source, bindir)
    restored = result['data']
    assert restored != data
    assert (restored / 'postgres/global/pg_control').read_bytes() == b'synthetic control'
    assert (restored / 'odoo/filestore' / odoo.DB / odoo.STORE_FNAME).read_bytes() == odoo.CONTENT
    fixture = odoo.OdooFixture(root, root, root, {}, None, None, root)
    fixture.use_restored_source(restored)
    assert fixture.src_data == restored / 'odoo'
    assert (fixture.dst_data / 'filestore' / odoo.DB / odoo.STORE_FNAME).read_bytes() == odoo.CONTENT
    bridge.assert_original_retained(result, bindir)
    (restored / 'postgres/global/pg_control').write_bytes(b'changed restored copy')
    bridge.assert_original_retained(result, bindir)


@pytest.mark.parametrize('changed', ['cluster', 'attachment', 'archive'])
def test_original_or_archive_modification_is_refused(lab, changed):
    root, data, source, bindir = lab
    result = bridge.make_restored_copy(root, data, source, bindir)
    paths = {'cluster': data / 'postgres/global/pg_control',
             'attachment': result['original_attachment'], 'archive': result['archive']}
    paths[changed].write_bytes(b'changed')
    with pytest.raises(bridge.BridgeError):
        bridge.assert_original_retained(result, bindir)


def test_archive_mismatch_refuses_before_extraction(lab, monkeypatch):
    root, data, source, bindir = lab
    make_archive = bridge.cold.make_archive
    def archive_then_mutate(*args):
        result = make_archive(*args)
        (data / 'postgres/global/pg_control').write_bytes(b'changed after archive')
        return result
    monkeypatch.setattr(bridge.cold, 'make_archive', archive_then_mutate)
    with pytest.raises(bridge.BridgeError, match='archive refused'):
        bridge.make_restored_copy(root, data, source, bindir)
    assert not (root / 'cold-restored').exists()


def test_running_source_is_refused_before_archiving(lab):
    root, data, source, bindir = lab
    (data / 'postgres/postmaster.pid').write_text('123\n')
    with pytest.raises(bridge.BridgeError, match='running'):
        bridge.make_restored_copy(root, data, source, bindir)
    assert not (root / 'cold-archive').exists()


def test_restored_attachment_corruption_cannot_fall_back_to_original(lab):
    root, data, source, bindir = lab
    result = bridge.make_restored_copy(root, data, source, bindir)
    (result['data'] / 'odoo/filestore' / odoo.DB / odoo.STORE_FNAME).write_bytes(b'corrupt')
    fixture = odoo.OdooFixture(root, root, root, {}, None, None, root)
    with pytest.raises(odoo.FixtureError):
        fixture.use_restored_source(result['data'])
    assert (source / 'filestore' / odoo.DB / odoo.STORE_FNAME).read_bytes() == odoo.CONTENT
