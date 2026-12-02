"""Lightweight harness tests: no database subprocesses are started."""
import importlib.util
import io
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch


BASE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cold_lab', BASE / 'tests/in_image/pg16_cold_backup_lab.py')
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)
spec = importlib.util.spec_from_file_location('backup', BASE / 'tools/pg17_backup_preflight.py')
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


class ColdLabTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / 'source/data'
        self.share = self.root / 'source/share/odoo_addons'
        (self.data / 'postgres/global').mkdir(parents=True)
        (self.data / 'postgres/PG_VERSION').write_text('16\n')
        (self.data / 'postgres/global/pg_control').write_bytes(b'synthetic control')
        (self.data / 'odoo/filestore').mkdir(parents=True)
        (self.data / 'odoo/filestore/value').write_bytes(b'synthetic file')
        self.share.mkdir(parents=True)
        (self.share / 'module').write_text('synthetic')

    def test_no_acknowledgement_refuses_before_any_subprocess(self):
        with patch.dict(os.environ, {}, clear=True), patch('sys.argv', ['lab']), \
             patch.object(lab.subprocess, 'run', side_effect=AssertionError('subprocess forbidden')):
            with self.assertRaisesRegex(lab.LabFailure, 'acknowledgement'):
                lab.main()

    def test_arguments_are_never_accepted(self):
        with patch.dict(os.environ, {'PG16_SYNTHETIC_LAB': lab.ACK}, clear=True), \
             patch('sys.argv', ['lab', '/some/path']), \
             patch.object(lab.subprocess, 'run', side_effect=AssertionError('subprocess forbidden')):
            with self.assertRaisesRegex(lab.LabFailure, 'no arguments'):
                lab.main()

    def test_generated_archive_passes_real_preflight_and_restores_files(self):
        path = lab.make_archive(self.data, self.share, self.root)
        with path.open('rb') as stream:
            result = backup.verify_archive(stream, path.stat().st_size, lab.SLUG, self.data, self.share, lab.BACKUP)
        self.assertEqual(result['verified_files'], 4)
        dest = self.root / 'restore'
        lab.extract_generated(path, dest)
        self.assertEqual((dest / 'data/odoo/filestore/value').read_bytes(), b'synthetic file')
        self.assertEqual((dest / 'share/odoo_addons/module').read_text(), 'synthetic')

    def test_restoration_limits_and_invalid_members_fail_closed(self):
        for name, kind in (('../escape', 'file'), ('data/link', 'link'), ('data/large', 'large')):
            with self.subTest(kind=kind):
                inner_raw = io.BytesIO()
                with tarfile.open(fileobj=inner_raw, mode='w:gz') as inner:
                    entry = tarfile.TarInfo(name)
                    if kind == 'link':
                        entry.type = tarfile.SYMTYPE
                        entry.linkname = '/outside'
                        inner.addfile(entry)
                    else:
                        entry.size = 2
                        inner.addfile(entry, io.BytesIO(b'xx'))
                outer_path = self.root / (kind + '.tar')
                with tarfile.open(outer_path, 'w') as outer:
                    app = inner_raw.getvalue()
                    entry = tarfile.TarInfo(lab.SLUG + '.tar.gz'); entry.size = len(app)
                    outer.addfile(entry, io.BytesIO(app))
                with patch.object(lab, 'MAX_RESTORE_BYTES', 1 if kind == 'large' else lab.MAX_RESTORE_BYTES):
                    with self.assertRaises(lab.LabFailure):
                        lab.extract_generated(outer_path, self.root / ('restore-' + kind))
        self.assertFalse((self.root / 'escape').exists())

    def test_preflight_refuses_missing_or_modified_data(self):
        path = lab.make_archive(self.data, self.share, self.root)
        (self.data / 'odoo/filestore/value').write_bytes(b'changed')
        with path.open('rb') as stream, self.assertRaises(backup.Refused):
            backup.verify_archive(stream, path.stat().st_size, lab.SLUG, self.data, self.share, lab.BACKUP)

    def test_cold_check_refuses_pid_and_unclean_state_without_starting_pg(self):
        cluster = self.data / 'postgres'
        pid = cluster / 'postmaster.pid'
        pid.write_text('synthetic')
        with patch.object(lab, 'run', side_effect=AssertionError('must not inspect a running cluster')):
            with self.assertRaisesRegex(lab.LabFailure, 'postmaster PID'):
                lab.assert_cold(cluster)
        pid.unlink()
        with patch.object(lab, 'run', return_value='Database cluster state: in production'):
            with self.assertRaisesRegex(lab.LabFailure, 'cleanly'):
                lab.assert_cold(cluster)
        with patch.object(lab, 'run', return_value='Database cluster state: shut down'):
            lab.assert_cold(cluster)


if __name__ == '__main__':
    unittest.main()
