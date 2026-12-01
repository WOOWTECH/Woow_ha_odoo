# Experimental PostgreSQL 16 → 17 logical migration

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

Isolated amd64 proof (2026-12-01): a real HA Odoo 18 / PG16.15 source with
32 synthetic contacts and 4 filestore attachments was restored to a dedicated
PG17.12 cluster. Odoo ORM data and hashes from an independently copied
filestore matched; source/target database owners, a test role, a sequence and
`pgcrypto` also matched. Missing stop confirmation, same port, an active
source client, a used target and an inaccessible source database were rejected.
The tests do not establish customer module, interruption, HA Supervisor,
aarch64 or PaaS end-to-end compatibility.
