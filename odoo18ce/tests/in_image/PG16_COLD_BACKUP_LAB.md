# Synthetic PG16 cold-backup restore lab

**Draft; real-PG execution has not been performed for this version.** Run only on
a separate disposable container host with sufficient free memory and disk. Do
not run it on the resource-constrained shared host or against any real data.
Do not mount data, credentials, sockets, or the host filesystem into the
container. This is a test, not an upgrade, a Supervisor restore, or a backup
procedure.

The script, running as the container's `postgres` user, creates its own small
PG16 cluster, synthetic rows, sequence, attachment and addon under a unique
0700 `/tmp` directory. It starts PG16 using a private Unix socket with TCP
disabled, stops it cleanly and checks `pg_controldata`, creates a nested
Supervisor-style archive, and invokes only `verify_archive` from the selected
local preflight module. It moves the source path away, makes a separate bad
restore with a damaged control file and requires PG16 to refuse that cluster;
then it extracts the original archive into a fresh directory, starts that
PG16 cluster and verifies the rows, sequence, attachment and addon. It stops
the server and removes its own scratch. Failure to stop is reported; remove
the isolated container to finish cleanup. No customer paths or command-line
input paths are accepted by the lab script. It emits fixed stage names, safe
command exit codes, whether the damaged-start log mentions `pg_control`, and
`pid_state` (`absent`, `stale`, `present`, or `unknown`), without dumping
database contents, raw logs or PID values. A stale PID is accepted only when
its owned regular PID file identifies the exact synthetic cluster and its
process is absent or a zombie. A live or unreadable PID is not assumed stale.
Cleanup signals a live process only after checking UID, PostgreSQL executable,
and working-directory identity and acquiring a Linux pidfd; if verification,
pidfd support, permission, or termination is unavailable, it preserves the
scratch and asks for removal of the isolated container. The original failure
is reported even if cleanup also fails.

The process checks a container marker, `postgres` uid, loopback-only interfaces
and a separate `/tmp` tmpfs, but these checks are defense in depth, not proof
that a host or runtime is safe. The container must be given **no host mounts**,
network access, published ports, service-account credentials or Docker socket.
Use Docker's default private PID namespace; never use `--pid=host`.
The script checks a physical PG16 copy, not Odoo startup or PG16→17 migration.
The archive and the source share one tmpfs: this does not demonstrate a
separate storage failure domain. The Python archive extractor is only for the
archive this test generates; it is not safe as a production restore tool.

## Example on an isolated runner

The previously examined HA Odoo 0.4.2 image ID below contained PG16. The
previous revision reached its cold backup preflight in an isolated HAOS test;
this PID and diagnostics revision has not been executed with real PG16. Import
that already verified image into the
isolated runner beforehand; the example does not pull an image. Have this
checkout and the particular reviewed preflight source available locally on
the runner. The example copies the committed laboratory preflight from this
branch. To assess the newer #337 preflight, separately copy its reviewed exact
`rootfs/usr/local/lib/pg17_backup_preflight.py` instead and retain its SHA-256;
that file was uncommitted in the locally observed #337 worktree and is not
included in this branch. Never copy or invoke its Supervisor `main` here.
The observed uncommitted file had SHA-256
`ad551598490a433904a5f54f3529ea20ec4fdb4df57123759d8e209b1b928bc4`;
the other worktree can change independently, so verify the hash again before
using it. Its observed `verify_archive` permits a missing share source and
does not itself require `pg_control` or reject backup-excluded paths inside
the cluster. This lab's valid synthetic input cannot demonstrate those cases
safe; the diagnostic must not be used to authorize a migration.

```bash
set -eu
cd /path/to/ha-odoo-pg16-cold-restore-20261202
image='sha256:8cc89a1e86186c7175095b1002803fa1eba9c65e450833fa3330cd90c9456da4'
preflight='odoo18ce/tools/pg17_backup_preflight.py'

# Refuse images that declare volumes: the test must have no data mounts.
volumes="$(docker image inspect "$image" --format '{{json .Config.Volumes}}')"
test "$volumes" = null || test "$volumes" = '{}'

container_id="$(docker create --pull=never --network none --read-only \
  --memory 1536m --memory-swap 1536m --cpus 1 --pids-limit 128 \
  --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev,mode=1777,size=768m \
  --label purpose=synthetic-pg16-cold-backup \
  --entrypoint /bin/sh "$image" -c 'exec sleep 600')"
trap 'docker rm -f -v "$container_id" >/dev/null 2>&1 || true' EXIT
docker start "$container_id" >/dev/null
docker cp odoo18ce/tests/in_image/pg16_cold_backup_lab.py \
  "$container_id:/tmp/pg16_cold_backup_lab.py"
docker cp "$preflight" "$container_id:/tmp/pg17_backup_preflight.py"
timeout 300s docker exec --user postgres \
  --env PG16_SYNTHETIC_LAB=synthetic-pg16-cold-restore-only \
  "$container_id" python3 /tmp/pg16_cold_backup_lab.py
docker rm -f -v "$container_id" >/dev/null
trap - EXIT
test -z "$(docker ps -aq --no-trunc --filter "id=$container_id")"
```

The `trap` removes **only this container ID** and its anonymous volumes on
success, failure or timeout. The container's `/tmp` is discarded with it.
When the script runs, record its `preflight_sha256`, image identity, exit code,
four PASS lines and cleanup check. A `timeout` or a container crash is a
failure, not a passed test. The image's `postgres` user, Python version and
the PG16 binary paths must be checked if a different image is used.

## Lightweight tests without PostgreSQL

From the repository root, the following tests only exercise guards, synthetic
archive construction/extraction and preflight; they never start a database:

```bash
PYTHONDONTWRITEBYTECODE=1 python -m pytest -p no:cacheprovider -q \
  odoo18ce/tests/test_pg16_cold_backup_lab.py
```
