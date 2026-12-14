"""Published Odoo 0.4.15 cold-copy check in a disposable CI workspace.

The Store runner owns the Supervisor mock, synthetic seed and verification.
Only the runner's generated /data is archived. No archive leaves the job.
"""
import json
import re
import sys
import tempfile
from pathlib import Path

# This code runs inside the pinned Store Python container. Its only mount is
# the test fixture directory. The original remains available for comparison.
COPY = r'''
from hashlib import sha256
from pathlib import Path
import json, os, shutil, tarfile, re

def check(condition, message):
    if not condition:
        raise RuntimeError(message)

def checksum(path):
    h = sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()

def copy_cold(base, root_check=True):
    source = base/"data"
    kept = base/"pre-restore"
    archive = base/"cold.tar"
    excluded = {"cache","logs","sessions"}
    check(not (kept.exists() or archive.exists()), "dirty test destination")
    check((source/"postgres/PG_VERSION").read_text().strip()=="17", "expected PostgreSQL 17")
    check(not (source/"postgres/postmaster.pid").exists(), "cluster still active")
    check(not source.is_symlink() and source.is_dir(), "unexpected source")
    uid, gid = base.stat().st_uid, base.stat().st_gid
    # Exercise every exclusion even if the application created no caches.
    for name in excluded:
        probe = source/"cold-fixture"/name/"transient"
        probe.parent.mkdir(parents=True)
        probe.write_bytes(b"excluded")
    def inventory(folder, omit=False):
        files={}
        for node in folder.rglob("*"):
            key=node.relative_to(folder)
            if omit and excluded.intersection(key.parts):
                continue
            check(not node.is_symlink() and (node.is_file() or node.is_dir()), "unexpected file type")
            files[str(key)] = checksum(node) if node.is_file() else None
        return files
    original=inventory(source, True)
    wal=sum(bool(re.fullmatch("postgres/pg_wal/[A-F0-9]{24}",k)) and v is not None for k,v in original.items())
    store=sum("filestore" in Path(k).parts and v is not None for k,v in original.items())
    check(wal>0 and store>0 and "postgres/global/pg_control" in original and "options.json" in original,
          "backup lacks WAL, control file, filestore or options")
    check(shutil.disk_usage(base).free>3*sum((source/k).stat().st_size for k,v in original.items() if v)+2**30,
          "insufficient capacity for archive and fresh restore")
    def filtered(member):
        return None if excluded.intersection(Path(member.name).parts) else member
    with tarfile.open(archive,"x") as out:
        out.add(source,arcname="data",filter=filtered)
    digest=checksum(archive)
    source.rename(kept)
    check(not source.exists() and checksum(archive)==digest, "restore preflight failed")
    with tarfile.open(archive,"r") as inp:
        for entry in inp.getmembers():
            path=Path(entry.name)
            check(path.parts and path.parts[0]=="data" and ".." not in path.parts
                  and (entry.isdir() or entry.isfile()), "unexpected archive member")
        inp.extractall(base,filter="data")
    check(source.stat().st_ino!=kept.stat().st_ino, "source reused")
    restored=inventory(source)
    check(restored==original and inventory(kept, True)==original, "cold restore content mismatch")
    check(not any(excluded.intersection(Path(k).parts) for k in restored), "exclusions not honored")
    if root_check:
        check(all(p.stat().st_uid==0 for p in [source/"postgres",*(source/"postgres").rglob("*")]),
              "expected a root-owned restored cluster")
    # UpgradeTestEnv writes the same generated options again as its host uid.
    # The database and filestore stay in the actual extracted ownership state.
    os.chown(source,uid,gid)
    os.chown(source/"options.json",uid,gid)
    return dict(archive_sha256=digest, archive_bytes=archive.stat().st_size, matched_files=sum(bool(v) for v in original.values()),
                wal_segments=wal, filestore_files=store, excluded=sorted(excluded), fresh_directory=True,
                root_owned_pg=root_check, original_intact=True)
'''
REPAIRED = r'''
from pathlib import Path
import json,stat,pwd,grp
p=Path("/cold/data/postgres")
owner=(p.stat().st_uid,p.stat().st_gid)
status=dict(cluster_mode=oct(stat.S_IMODE(p.stat().st_mode)),postgres=owner==(pwd.getpwnam("postgres").pw_uid,grp.getgrnam("postgres").gr_gid),
            consistent=all((x.stat().st_uid,x.stat().st_gid)==owner for x in p.rglob("*")))
print(json.dumps(status))
'''


def require(value, reason):
    if not value:
        raise ValueError(reason)


def run(image, config_path):
    sys.path.insert(0, str(Path(".ci-upgrade-tooling/.addon-sync").resolve()))
    import upgrade_runtime as store
    import yaml

    config = yaml.safe_load(config_path.read_text())
    require(config.get("backup") == "cold" and config["backup_exclude"] ==
            ["**/cache", "**/logs", "**/sessions"], "backup policy changed")
    record = {}
    base_env = store.UpgradeTestEnv

    class ColdEnv(base_env):
        seeded = False

        def run_hook(self, hook, phase, image, config, timeout):
            data = super().run_hook(hook, phase, image, config, timeout)
            if phase == "old" and hook == "seed":
                self.seeded = data["passed"] is True
            return data

        def helper(self, code, readonly=False):
            bind = f"type=bind,source={self.data},target=/cold" + (",readonly" if readonly else "")
            return json.loads(store.docker("run", "--rm", "--network", "none", "--mount", bind,
                                           "--entrypoint", "python3", image if readonly else store.MOCK_IMAGE,
                                           "-I", "-B", "-c", code))

        def stop(self, container, config):
            if not self.seeded:
                return super().stop(container, config)
            require(container in (f"{self.prefix}-old", f"{self.prefix}-new"), "unexpected phase")
            store.docker("stop", "-t", "120", container)
            state = json.loads(store.docker("inspect", container))[0]["State"]
            require(state["Status"] == "exited" and not state["OOMKilled"] and state["ExitCode"] != 137,
                    "container did not stop cleanly")
            store.docker("rm", container)
            bind = f"type=bind,source={self.data}/data,target=/data,readonly"
            control = store.docker("run", "--rm", "--network", "none", "--mount", bind, "-e", "LC_ALL=C",
                                   "--entrypoint", "/usr/lib/postgresql/17/bin/pg_controldata", image, "/data/postgres")
            require(re.search(r"^Database cluster state:\s+shut down\s*$", control, flags=re.M), "unclean cluster")
            redo = re.search(r"^Latest checkpoint's REDO WAL file:\s+([A-F0-9]{24})\s*$", control, flags=re.M)
            require(redo and re.search(r"^Database system identifier:\s+[0-9]+\s*$", control, flags=re.M),
                    "missing cluster identity or checkpoint WAL reference")
            if container == f"{self.prefix}-new":
                record["postgres_after_restart"] = self.helper(REPAIRED, readonly=True)
                record["after_verification"] = "shut down"
                return
            record["cluster"] = "shut down"
            record["copy"] = self.helper(COPY + '\nprint(json.dumps(copy_cold(Path("/cold"))))')
            restored = store.docker("run", "--rm", "--network", "none", "--mount", bind, "-e", "LC_ALL=C",
                                    "--entrypoint", "/usr/lib/postgresql/17/bin/pg_controldata", image, "/data/postgres")
            require(restored == control, "different PostgreSQL control data after restore")
            store.docker("run", "--rm", "--network", "none", "--mount", bind, "--entrypoint", "sh",
                         store.MOCK_IMAGE, "-c", 'test -s "$1"', "verify", "/data/postgres/pg_wal/" + redo.group(1))
            record["identical_control_and_redo_wal_present"] = True
            print("COLD_COPY_OK " + json.dumps(record, sort_keys=True), flush=True)

    store.UpgradeTestEnv = ColdEnv
    try:
        with tempfile.TemporaryDirectory(prefix="cold-0415-", ignore_cleanup_errors=True) as work:
            report = store.upgrade_test("odoo18ce", "odoo18ce", image, config, image, config, work)
    finally:
        store.UpgradeTestEnv = base_env
    for phase in report["phases"]:
        print("PHASE", phase["phase"], phase["started"],
              [(h["hook"], [(c["name"], c["result"]) for c in h["checks"]]) for h in phase["hooks"]], flush=True)
    require(record.get("cluster") == record.get("after_verification") == "shut down"
            and record.get("copy", {}).get("root_owned_pg") is True,
            "missing cold restore")
    require(record.get("postgres_after_restart") == {"cluster_mode":"0o700","postgres":True,"consistent":True},
            "the restored PostgreSQL cluster did not regain its expected ownership and mode")
    return report, record
