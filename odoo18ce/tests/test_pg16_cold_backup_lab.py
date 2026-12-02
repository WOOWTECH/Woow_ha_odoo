"""Lightweight harness tests: no database subprocesses are started."""
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
import unittest
from unittest.mock import patch


BASE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cold_lab', BASE / 'tests/in_image/pg16_cold_backup_lab.py')
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)
# The production script uses sibling imports.  Supply that path only during
# module loading, independent of which other test happens to be collected.
with patch.object(sys, 'path', [str(BASE / 'tools'), *sys.path]):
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

    def test_independent_import_restores_sys_path(self):
        script = '''
import runpy, sys
before = sys.path[:]
runpy.run_path(sys.argv[1], run_name='cold_lab_import_probe')
assert sys.path == before, 'test import leaked a tools path'
'''
        result = subprocess.run([sys.executable, '-I', '-c', script, __file__],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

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

    def test_pid_file_states_are_fail_closed(self):
        cluster = self.data / 'postgres'
        pidfile = cluster / 'postmaster.pid'
        self.assertEqual(lab.pid_status(cluster), ('absent', None))
        pidfile.write_text('12345\n%s\n' % cluster)
        for proc, expected in (('stale', ('stale', None)), ('present', ('present', 12345)),
                               ('unknown', ('unknown', None))):
            with self.subTest(proc=proc), patch.object(lab, 'process_status', return_value=proc):
                self.assertEqual(lab.pid_status(cluster), expected)
        for bad in ('', '1\n%s\n' % cluster, '12345\n/other\n', 'bad\n%s\n' % cluster):
            pidfile.write_text(bad)
            self.assertEqual(lab.pid_status(cluster), ('unknown', None))
        pidfile.unlink()
        pidfile.symlink_to('/etc/passwd')
        self.assertEqual(lab.pid_status(cluster), ('unknown', None))

    def test_zombie_and_missing_processes_are_stale(self):
        for contents, expected in ((b'123 (synthetic) Z 1 0', 'stale'),
                                   (b'123 (name with ) chars) S 1 0', 'present'),
                                   (b'broken', 'unknown')):
            with self.subTest(expected=expected), patch('builtins.open', return_value=io.BytesIO(contents)):
                self.assertEqual(lab.process_status(123), expected)
        with patch('builtins.open', side_effect=FileNotFoundError):
            self.assertEqual(lab.process_status(123), 'stale')
        with patch('builtins.open', side_effect=PermissionError):
            self.assertEqual(lab.process_status(123), 'unknown')

    def test_expected_damaged_start_accepts_stale_pid_only_after_control_evidence(self):
        cluster = self.data / 'postgres'
        sock = self.root / 'sock'; sock.mkdir()
        def fail_start(*_args):
            (sock / 'postgres.log').write_text('synthetic pg_control error')
            raise lab.CommandFailure('pg_ctl', 1)
        for state in ('stale', 'absent'):
            with self.subTest(state=state), \
                 patch.object(lab, 'run', side_effect=lab.CommandFailure('pg_controldata', 1)), \
                 patch.object(lab, 'ctl', side_effect=fail_start), \
                 patch.object(lab, 'pid_status', return_value=(state, None)), \
                 redirect_stdout(io.StringIO()):
                lab.check_damaged_cluster(cluster, sock)
        with patch.object(lab, 'run', side_effect=lab.CommandFailure('pg_controldata', 1)), \
             patch.object(lab, 'ctl', side_effect=fail_start), \
             patch.object(lab, 'pid_status', return_value=('present', 12345)), \
             redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(lab.LabFailure, 'not safely resolved'):
                lab.check_damaged_cluster(cluster, sock)
        with patch.object(lab, 'run', side_effect=lab.CommandFailure('pg_controldata', 1)), \
             patch.object(lab, 'ctl', side_effect=lab.CommandFailure('pg_ctl', 1)), \
             redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(lab.LabFailure, 'unconfirmed reason'):
                lab.check_damaged_cluster(cluster, sock)

    def test_cleanup_never_signals_stale_or_unknown_pid(self):
        states = [('stale', None), ('absent', None), ('unknown', None), ('absent', None)]
        with patch.object(lab, 'pid_status', side_effect=states), \
             patch.object(lab, 'stop_verified_process', side_effect=AssertionError('must not signal')), \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertFalse(lab.cleanup_clusters(self.root))

    def test_pidfd_stop_requires_matching_uid_executable_and_cluster(self):
        cluster = self.data / 'postgres'
        proc = SimpleNamespace(st_uid=os.geteuid(), st_dev=1, st_ino=1)
        executable = SimpleNamespace(st_uid=os.geteuid(), st_dev=2, st_ino=2)
        directory = SimpleNamespace(st_uid=os.geteuid(), st_dev=3, st_ino=3)
        def fake_stat(path):
            name = str(path)
            if name == '/proc/12345': return proc
            if name in ('/proc/12345/exe', str(lab.BIN / 'postgres')): return executable
            if name in ('/proc/12345/cwd', str(cluster)): return directory
            raise AssertionError(name)
        with patch.object(lab.os, 'pidfd_open', return_value=42, create=True), \
             patch.object(lab.os, 'close'), patch.object(lab.os, 'stat', side_effect=fake_stat), \
             patch.object(lab.signal, 'pidfd_send_signal', create=True) as send, \
             patch.object(lab.select, 'select', return_value=([42], [], [])), \
             patch.object(lab, 'pid_status', return_value=('stale', None)):
            self.assertTrue(lab.stop_verified_process(cluster, 12345))
            send.assert_called_once_with(42, lab.signal.SIGINT, None, 0)
        other = SimpleNamespace(st_uid=os.geteuid() + 1, st_dev=1, st_ino=1)
        proc = other
        with patch.object(lab.os, 'pidfd_open', return_value=42, create=True), \
             patch.object(lab.os, 'close'), patch.object(lab.os, 'stat', side_effect=fake_stat), \
             patch.object(lab.signal, 'pidfd_send_signal', create=True) as send:
            self.assertFalse(lab.stop_verified_process(cluster, 12345))
            send.assert_not_called()

        for changed_part in ('executable', 'directory'):
            proc = SimpleNamespace(st_uid=os.geteuid(), st_dev=1, st_ino=1)
            def mismatch_stat(path):
                name = str(path)
                if name == '/proc/12345': return proc
                if name == '/proc/12345/exe' and changed_part == 'executable':
                    return SimpleNamespace(st_dev=77, st_ino=77)
                if name == '/proc/12345/cwd' and changed_part == 'directory':
                    return SimpleNamespace(st_dev=77, st_ino=77)
                if name in ('/proc/12345/exe', str(lab.BIN / 'postgres')): return executable
                if name in ('/proc/12345/cwd', str(cluster)): return directory
                raise AssertionError(name)
            with self.subTest(changed_part=changed_part), \
                 patch.object(lab.os, 'pidfd_open', return_value=42, create=True), \
                 patch.object(lab.os, 'close'), patch.object(lab.os, 'stat', side_effect=mismatch_stat), \
                 patch.object(lab.signal, 'pidfd_send_signal', create=True) as send:
                self.assertFalse(lab.stop_verified_process(cluster, 12345))
                send.assert_not_called()

    def test_pidfd_wait_timeout_is_not_reported_as_cleanup_success(self):
        cluster = self.data / 'postgres'
        item = SimpleNamespace(st_uid=os.geteuid(), st_dev=1, st_ino=1)
        with patch.object(lab.os, 'pidfd_open', return_value=42, create=True), \
             patch.object(lab.os, 'close'), patch.object(lab.os, 'stat', return_value=item), \
             patch.object(lab.signal, 'pidfd_send_signal', create=True), \
             patch.object(lab.select, 'select', return_value=([], [], [])):
            self.assertFalse(lab.stop_verified_process(cluster, 12345))

    def test_cleanup_failure_does_not_mask_original_failure(self):
        work = self.root / 'work'; work.mkdir()
        errors = io.StringIO()
        with patch.object(lab, 'require_isolation'), patch.object(lab.tempfile, 'mkdtemp', return_value=str(work)), \
             patch.object(lab, 'exercise', side_effect=lab.LabFailure('original failure')), \
             patch.object(lab, 'cleanup_clusters', return_value=False), redirect_stderr(errors):
            with self.assertRaisesRegex(lab.LabFailure, '^original failure$'):
                lab.main()
        self.assertIn('cleanup incomplete', errors.getvalue())
        self.assertTrue(work.is_dir())


if __name__ == '__main__':
    unittest.main()
