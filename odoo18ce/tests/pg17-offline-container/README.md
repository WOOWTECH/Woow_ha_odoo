# PG16→17 synthetic end-to-end test in a network-disabled container

This is a **test harness**, not an upgrade procedure. It runs the actual
`pg16_to_pg17_logical.py`, the actual format-3 hold-epoch cutover candidate,
and actual PostgreSQL 16 and 17. No HA, Odoo, customer data or existing data
are accepted. The test creates its own clusters and SQL inside a newly created
private `/tmp` directory. **Do not run it directly on a shared host.**

## Coverage

1. Seed a new PG16 with two synthetic databases, a role, database ownership,
   bytea data and an identity sequence. Start an empty, distinct PG17.
2. Invoke the real helper, injecting a failure at restore by a test-only psql
   wrapper which creates a synthetic partial table and returns failure. Check
   the source remains readable, a retry against this dirty PG17 is refused,
   and no cutover is attempted. Start a fresh PG17 for the successful run.
3. Invoke the real logical helper successfully and compare both databases,
   role ownership, attachment-like bytes and sequence values. Stop both and
   establish the laboratory hold.
4. Kill the actual cutover after the first successful rename; check the
   persistent journal and execute rollback, then perform another begin.
5. Verify the addon startup guard still refuses. Deliberately start PG17 only
   inside the disposable test container, commit a PG17-only row, stop PG17,
   and assert rollback refuses while preserving PG16, PG17 and the journal.
   Read the new row back from PG17 and verify it is absent from preserved PG16.

The three cutover confirmation flags are synthetic test inputs, **not** proof
of a backup. The helper's source is trusted test-generated SQL. This does not
restore an HA Supervisor backup, launch Odoo, exercise a real filestore,
prove crash/power-loss durability, verify all Odoo addons or extensions, or
fence other controllers. The distinct earlier `e47b8b9` exposure-intent draft
is not an ancestor of this hold-epoch base and is not included in this test.

## Offline image prerequisites and execution

Prepare and verify a trusted **local base image** in advance; no image build
or test should pull from a registry. It must contain GNU `timeout`, bash,
Python 3, runnable PG16 binaries at `/opt/pg16/bin`, runnable PG17 binaries at
`/opt/pg17/bin`, their `initdb` share files and runtime libraries, UTF-8 support,
and `pg_dumpall`/`pg_dump`/`psql`/`pg_controldata`/`pg_isready`/`postgres`.
The PG17 client must be able to connect to both servers. Pin and independently
verify the base image digest and PostgreSQL provenance before the offline run.
The Containerfile deliberately has no `RUN`, package installation or fetch.

From this checkout on a **separate disposable test host**, substitute the local
image reference/digest and use a compatible local Docker or Podman runtime:

```sh
podman build --pull=never --network=none \
  --build-arg PG_LAB_IMAGE='localhost/verified-pg16-pg17:local' \
  -f odoo18ce/tests/pg17-offline-container/Containerfile \
  -t localhost/pg17-synthetic-e2e:local .

podman run --rm --pull=never --init --network=none --read-only \
  --user 65532:65532 --cap-drop=all --security-opt=no-new-privileges \
  --memory=1536m --cpus=2 --pids-limit=128 \
  --tmpfs /tmp:rw,exec,nosuid,nodev,size=1g,mode=1777 \
  localhost/pg17-synthetic-e2e:local
```

Use an **otherwise empty container**, no bind mounts, host networking, secrets,
credentials, customer images or shared volumes. The runtime provides a private
PID/network/mount namespace; configure disk and memory quotas appropriate to the
remote host. The harness refuses root, missing container marker, non-loopback
network interfaces, and `/tmp` that is not an executable tmpfs. These checks
are defense in depth and **cannot prove** container isolation, image trust,
absence of host mounts or a hostile co-tenant; the runtime flags and operator
must provide those guarantees. Loopback TCP exists only inside the container
because the existing logical helper requires `127.0.0.1`. Each contacted
server is checked against its newly created data directory before test writes.

The test uses newly selected loopback ports, short PG startup/SQL timeouts,
small PG buffers and 600 seconds total (`timeout` in the Containerfile).
Subprocess timeout kills its own command process group; PostgreSQL cleanup
signals only the exact direct child started by the test. `--init`/`--rm` and
the disposable container are required to clean up descendants after uncatchable
termination. A nonzero exit, refusal, timeout or missing `PASS` is **not** a
pass. If `initdb` cannot discover its share directory in the base image, append
`--pg16-share /opt/pg16/share --pg17-share /opt/pg17/share` to the run command
using the actual locations inside that verified image.

## Present evidence

The host-side preflight tests use doubles and do not start PostgreSQL. The
remote image has not been assembled or run for this commit: the shared host
must not start PostgreSQL/Odoo or run this container. A successful remote result
requires the exact command, image digest, PostgreSQL versions, exit status and
`PASS` line to be recorded by the remote operator.
