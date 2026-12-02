# Experimental PostgreSQL 16 → 17 logical migration

The draft addon starts PG17 only for new or existing PG17 clusters. It fails
closed on PG16 and known migration remnants; this helper is not wired into
startup. In particular, it is not a procedure for bypassing that guard.
An interrupted addon initialization leaves `postgres-init-in-progress`; the
guard blocks even if `PG_VERSION` and `pg_control` already exist. Preserve
the directory and investigate rather than removing this marker blindly.

`pg16_to_pg17_logical.py` is a **laboratory migration primitive**, not an
addon upgrade or production restore procedure. It is not installed in the
image, run on startup, or connected to the PaaS interface. The migration must
not be applied to a shared PostgreSQL server. The source is trusted: restoring
its dump executes SQL chosen by its superusers as a target superuser.

The helper connects only to separate PostgreSQL servers on IPv4 loopback. It
requires a PG16 source, a fresh dedicated PG17 target initialized with a
unique `ha_migration_...` superuser, a private dump directory, and explicit
confirmation that every source writer has been stopped. Both servers must be
isolated from applications and other users for the entire migration. Checking
active connections once does not prevent a new writer from connecting later.
It rejects incompatible template0 locale/encoding, source connections,
non-default tablespaces, prepared transactions, replication slots and
subscriptions, inaccessible databases, and common signs of an already-used
target. These checks are defense in depth, not proof that an arbitrary target
is pristine: create a fresh isolated cluster for each attempt.

PG17 `pg_dumpall` dumps the complete source and `psql` restores into the new
target with errors treated as fatal. The helper restores database owners,
compares the database and role inventories, retains the temporary superuser,
and never switches, removes or overwrites the source. The SQL dump contains
password hashes and other private information. Directory mode is checked,
but encryption, storage capacity, secure deletion and retention remain the
caller's responsibility. A failure can leave a partially restored target and a
dump; never reuse either without a separate, safe recovery procedure.

The helper does not coordinate an Odoo stop, make or validate a Supervisor
backup, copy the filestore or addons, validate application data, resolve
external dependencies, remove the temporary superuser, switch directories,
recover after interruption, or start Odoo on PG17. Those are release blockers
for an automated HA addon upgrade and PaaS portability. Do not use it for a
customer migration or claim addon backup/restore is implemented.

## Laboratory directory-switch candidate

`pg17_cutover_candidate.py` is a separate, operator-run experiment. It is not
installed in the addon or invoked at startup. In a sandbox containing a
cleanly stopped PG16 `postgres` and a cleanly stopped, already migrated and
independently validated `postgres17-staging`, `begin` requires three explicit
operator attestations (`--confirm-backup`, `--confirm-data`, and
`--confirm-isolation`). These flags are assertions, not automatic proof of
backup integrity, application consistency or exclusive access. This tool
does not perform the logical migration or validate its result.

`begin` writes and fsyncs a journal before moving PG16 to
`postgres16-preserved` and PG17 to `postgres`, using no-replace renames and
fsync after each move. The startup gate blocks while the journal exists.
After interruption, `resume` completes the moves and `rollback` restores
PG16 while retaining PG17 in staging. An incomplete or corrupt journal,
unexpected layout, interrupted initialization, active PID, unclean shutdown,
external WAL/tablespaces, links or special files anywhere in a cluster, or
changed cluster identity or contents stops recovery without deletion. Each
inspection reads and hashes every regular file in both clusters, including
WAL, and records paths and permission bits; this may take substantial time
and I/O. It compares the result at each recovery step, and refuses changes
even if `pg_control` is unchanged. Format 2 journals contain these hashes;
older format 1 journals cannot be resumed with this version and must be
preserved for manual investigation.
An incomplete journal created before `state.json` is durable requires manual
investigation. The guard also blocks the retained staging directory after a
rollback. `finish` removes the journal only in the switched layout and with
all three attestations repeated; after that, this tool refuses rollback.
Once PG17 has accepted writes the retained PG16 directory is stale. A cluster
tree hash is not proof of a valid or consistent migration, nor does it cover
Odoo filestore/addons outside the clusters. It cannot exclude a concurrent
writer or changes made and undone between inspections, and the flock
only coordinates cooperating invocations; all writers and services must stay
isolated until the operator finishes. Neither the journal nor a second
directory is a backup. The journal and rename durability depend on filesystem
and storage honoring fsync. Do not use this experiment on customer data.

Sandbox evidence (2026-12-01): PG16.16 and PG17.12 were run in an isolated
amd64 Kubernetes pod with synthetic data. Logical restore preserved 100 rows,
a sequence, a large object and `pgcrypto`. A missing PG17 `adminpack`
extension caused a real partial restore failure; PG16 and the dump remained.
A simulated interruption after the first fsynced rename blocked startup;
resume, pre-start rollback, a second cutover and PG17 data reads succeeded.
In another sandbox trial PG17 was started manually while the journal blocked
normal startup, then written and stopped; the changed control file caused
rollback to refuse, retaining both clusters. This did not test a power loss,
Supervisor, Odoo or application attachments.

Isolated amd64 proof (2026-12-01): a real HA Odoo 18 / PG16.15 source with
32 synthetic contacts and 4 filestore attachments was restored to a dedicated
PG17.12 cluster. Odoo ORM data and hashes from an independently copied
filestore matched; source/target database owners, a test role, a sequence and
`pgcrypto` also matched. Missing stop confirmation, same port, an active
source client, a used target and an inaccessible source database were rejected.
The tests do not establish customer module, interruption, HA Supervisor,
aarch64 or PaaS end-to-end compatibility.
