"""Bridge the existing synthetic cold archive helpers to the offline E2E test.

No supplied backup or input data path: callers pass only paths created by the
same disposable, isolated harness. This is not a Supervisor restore adapter.
"""
import importlib.util
from pathlib import Path
import sys
import tarfile

from synthetic_odoo_migration import DB, CONTENT, STORE_FNAME, copy_synthetic_filestore

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cold = _load('synthetic_cold_helpers', ROOT / 'tests/in_image/pg16_cold_backup_lab.py')
# preflight imports its real sibling modules; only the repository tools path.
_saved_path = sys.path[:]
try:
    sys.path.insert(0, str(TOOLS))
    import pg17_backup_preflight as preflight
    import pg17_cutover_candidate as cutover
finally:
    sys.path[:] = _saved_path


class BridgeError(ValueError):
    pass


def _fingerprint(cluster, pg16_bin):
    try:
        return cutover.fingerprint(cluster, 16, Path(pg16_bin))
    except cutover.Refused as exc:
        raise BridgeError('synthetic PG16 refused: ' + str(exc)) from None


def make_restored_copy(root, data, source_odoo, pg16_bin):
    root, data, source_odoo = Path(root), Path(data), Path(source_odoo)
    cluster = data / 'postgres'
    # fingerprint invokes the real pg_controldata and rejects a live or unclean PG16.
    original = _fingerprint(cluster, pg16_bin)
    synthetic_share = root / 'synthetic-share/odoo_addons'
    synthetic_share.mkdir(parents=True, mode=0o700)
    (synthetic_share / 'synthetic.txt').write_text('synthetic test only\n')
    copy_synthetic_filestore(source_odoo / 'filestore' / DB, data / 'odoo/filestore' / DB)
    original_attachment = data / 'odoo/filestore' / DB / STORE_FNAME
    archives = root / 'cold-archive'; archives.mkdir(mode=0o700)
    backup = cold.make_archive(data, synthetic_share, archives)
    before = cold.file_digest(backup)
    try:
        with backup.open('rb') as stream:
            preflight.verify_archive(stream, backup.stat().st_size, cold.SLUG, data,
                                     synthetic_share, cold.BACKUP)
        restored = root / 'cold-restored'; restored.mkdir(mode=0o700)
        cold.extract_generated(backup, restored)
    except (preflight.Refused, cold.LabFailure, tarfile.TarError) as exc:
        raise BridgeError('synthetic cold archive refused: ' + type(exc).__name__) from None
    restored_data = restored / 'data'
    if _fingerprint(restored_data / 'postgres', pg16_bin) != original:
        raise BridgeError('restored PG16 differs from the original cold cluster')
    if (restored_data / 'odoo/filestore' / DB / STORE_FNAME).read_bytes() != CONTENT:
        raise BridgeError('restored synthetic attachment differs')
    if cold.file_digest(backup) != before:
        raise BridgeError('synthetic archive changed during restore')
    return {'data': restored_data, 'original_data': data, 'archive': backup,
            'archive_sha256': before, 'original_fingerprint': original,
            'original_attachment': original_attachment}


def assert_original_retained(result, pg16_bin):
    if _fingerprint(result['original_data'] / 'postgres', pg16_bin) != result['original_fingerprint']:
        raise BridgeError('original PG16 cold source changed')
    if (result['original_attachment'].read_bytes() != CONTENT
            or cold.file_digest(result['archive']) != result['archive_sha256']):
        raise BridgeError('original synthetic attachment or archive changed')
