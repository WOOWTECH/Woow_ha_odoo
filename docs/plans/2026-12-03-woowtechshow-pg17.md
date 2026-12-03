# woowtechshow PostgreSQL 17 Implementation Plan

**Goal:** Upgrade the Odoo service on woowtechshowha from PostgreSQL 16.15 to 17 after a rehearsal with its real six-database backup, retaining verified recovery material.

**Architecture:** An operator supervises one host and one service. Supervisor performs the cold backup; an independent copy is retained on pi1. A network-isolated container restores the actual backup, fingerprints the databases and attachments, converts a separate copy, and verifies Odoo before any live cutover. The public automatic upgrader and PaaS interface are separate work.

**Tech Stack:** Home Assistant Supervisor, Docker, PostgreSQL 16/17, Odoo 18, SSH, Python.

## 1. Establish ownership and capture the source

- Check the other migration task's ownership and actual active jobs before a service operation. Do not overwrite its coordination record or claim an implemented global lock.
- Record the source slug, immutable image, version, UID/GID, mounts, restart policy, route and dependency settings privately. Never publish options or database contents.
- Pin the source image for recovery. Determine a Supervisor-supported candidate deployment method; do not relabel an unpublished candidate as a stable release.
- Verify free space immediately before each bulk operation. Initial conservative allowance: 12 GiB on pi1 for image export, native archive and verification copies; 24 GiB on HAOS for archive, expanded copy, PG16 working copy, PG17 staging and retained PG16. Recalculate after minimum backup scope is established.

## 2. Create a real, independently recoverable backup

- Disable automatic restart/update while stopped, preserving the original settings privately.
- Stop the whole Odoo addon through Supervisor and verify no running container/process uses its data; confirm clean PostgreSQL shutdown.
- Create the native cold backup including all actual dependencies. `/data` contains the database and filestore; app_config and any used share paths must be accounted for explicitly.
- Copy the archive to pi1 over authenticated SSH into a mode-0700 task directory, keep credentials private and compare SHA-256. Retain both copies. Inspect the archive's actual contents before treating it as restorable.
- Resume the original PG16 service after the rehearsal snapshot, restore its restart settings and verify HTTP/DB health. A later cutover requires a fresh consistent snapshot, not this now-stale one.

## 3. Rehearse with the actual source data

- Use a task-owned container with no external network and no writable source mounts. Restore only to its private volume.
- Repair restored ownership to the immutable source image's actual postgres/odoo IDs, then start PG16 on private sockets.
- Collect full table/sequence/role metadata and file checksums; keep detailed evidence private, emit counts and hashes only.
- Run the actual startup migrator against the restored cold PG16 copy. It uses PostgreSQL `pg_upgrade` in copy mode on a second working copy; preserve the original PG16 restore, source and migration evidence. The earlier logical helper remains an alternative experiment, not the chosen startup path.
- Compare database rows, sequences, roles, extensions and every referenced filestore object. Load the real Odoo registries and read records/attachments with all external network and cron disabled.
- Exercise failure recovery to the independent PG16 copy and compare the same evidence. A bare archive checksum is not recovery verification.

## 4. Implement and verify the installation path

- Address the actual CI failure: candidate 0.4.14 currently refuses PG16. Do not remove its guard without a validated conversion path.
- Any normal addon release must pass the required stable-to-candidate and 0.4.2-to-candidate tests. A one-host test deployment must be explicitly identified as such and managed by Supervisor, with its identity/routing impact recorded.
- Verify old-image recovery and Supervisor native restore with the real snapshot in isolation before using that procedure on the source.

## 5. Cut over and retain recovery

- Recheck ownership/capacity, stop all writers, make a fresh native backup and independent copy, convert and repeat data validation.
- Preserve the source cluster; switch the verified candidate through Supervisor and verify all six databases, attachments, HTTP, MCP and original addresses.
- Record the point at which PG17 is exposed to writes. After that point, restoring PG16 is a data-loss operation unless new writes are recovered; never perform automatic stale rollback.
- Keep original data and backup archives until explicitly released. Publish only redacted evidence and record actual downtime, versions and outstanding limitations.

## Current evidence

- Source: addon `1b7b4ce7_odoo18ce` 0.4.2 / PG16.15; still running at initial inspection.
- Real 0.4.2 upgrade CI failed because PG16 startup conversion is not wired; lint/static success does not imply upgrade success.
- Real source has six databases, four using pg_trgm; no user tablespaces, replication slots/subscriptions, prepared transactions or invalid indexes found.
- One database has no installed base module version in the source inventory. Establish its existing condition and compare like-for-like; do not repair it implicitly during the PostgreSQL upgrade.

## Same-day implementation decision

Native same-slug updates cannot select an unpublished image/version. The existing store must legitimately publish the candidate after required CI succeeds. Implement `rootfs/usr/local/lib/postgres-migrate.py`, dispatch from `00-postgres-init.sh` only for a complete PG16 layout, and retain the run-stage guard. Migration must not start the source cluster or use hard links; upgrade a separate working copy and preserve the original. Required runtime evidence includes actual startup, interrupted conversion refusing restart, and source hashes unchanged.

The Hermes batch currently records an unresolved item and an explicit hold on further runtime migrations. Priority clarification is pending; image export, implementation and isolated synthetic validation can proceed without stopping the actual Odoo service. This is an operational coordination requirement, not a missing SSH permission.
