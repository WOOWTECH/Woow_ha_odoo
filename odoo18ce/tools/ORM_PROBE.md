# Experimental isolated multi-database Odoo ORM read probe

`pg17_orm_probe.py` is an operator-run laboratory tool, not installed in the
addon, an upgrade hook, or PaaS acceptance. Do not use it on a live service or
the only copy of a backup. This exercise used synthetic data only and did not
connect to HA or access customer data.

## Required isolation

Run only inside a disposable, network-disabled container/VM that has:

* a non-root user, **all Linux capabilities dropped**, an isolated network
  namespace with only `lo`, and no network routes; the tool checks these and
  refuses if it cannot establish them;
* no host network, host process namespace, host mounts, Docker/containerd/SSH
  agent sockets, or other Unix socket proxies. Mount only the private PG Unix
  socket and the trusted Odoo runtime/addon files needed for the probe. TCP
  isolation alone does not block a mounted Unix-socket proxy;
* read-only runtime and addon mounts, a fresh writable scratch data directory,
  a private PostgreSQL Unix socket and a separate **disposable** PG17 clone.
  The PG clone itself needs writable storage and must not be the baseline or
  only backup;
* trusted interpreter, Odoo modules and PostgreSQL functions. Loading a
  registry executes addon Python code. Security-definer SQL functions, custom
  raw connections, native extensions or malicious code may have side effects
  that cannot be ruled out by this script. Use stronger VM/container and
  filesystem isolation, with no external services or credentials mounted.

The kernel seccomp filter is installed in each worker before Odoo imports. It
allows Unix-domain sockets for PostgreSQL, refuses non-Unix socket creation,
`bind`/`listen`, namespace changes, selected process-escape and io_uring
syscalls. Odoo uses an empty `/dev/null` configuration, `--no-http`, zero cron threads and zero
workers; the tool does not invoke an HTTP server or module upgrade. The filter
is defense in depth and **does not identify which pathname Unix socket a
process connects to**. The container's network and mount isolation are
essential to prohibit external communications and HTTP-over-Unix proxies.
The tool does not verify all mount topology or prevent an authorized module
from changing files on mounts it can write.

Give the probe a separate PostgreSQL login with no superuser, CREATEDB,
CREATEROLE, replication, BYPASSRLS, role memberships, database ownership,
database/schema CREATE, table writes, or sequence USAGE/UPDATE. It needs
CONNECT, schema USAGE, and SELECT on the tables/sequences Odoo requires.
The tool checks these privileges and PG major version 17. Permissions are
necessary but not sufficient to establish a harmless role: functions and
custom addons require independent review. Default ACLs, other schemas,
extensions and connection pools can cause a safe refusal or registry failure.

Odoo 18 resets transactions to read/write even if libpq `PGOPTIONS` requests
read-only. This probe adds a guard to set `SET TRANSACTION READ ONLY` before
each Odoo cursor transaction and verifies the setting before ORM reads. This
uses Odoo internals and must be revalidated for the exact Odoo build; it does
not intercept direct connections, internal code bypassing that cursor, or
security-definer side effects. Failures and missing privileges should remain
failures, not be solved by granting broad write access. The database and scratch
directory must always be disposable.

## Input and output

Run the script using the Python interpreter containing the matching Odoo
runtime. Send a private JSON configuration on stdin and close it; no database
name or password is passed on the command line. For example, with synthetic
placeholder names only:

```json
{
  "databases": ["synthetic_a", "synthetic_b"],
  "socket_dir": "/isolated/pg-socket",
  "port": 55432,
  "db_user": "probe_reader",
  "db_password": "",
  "addons_path": "/isolated/odoo/addons,/isolated/extra-addons",
  "data_dir": "/isolated/scratch",
  "python_path": "/isolated/odoo-source",
  "timeout_seconds": 60
}
```

`python_path` and `db_password` may be omitted; `python_path` is a single
absolute directory added only after the network filter is installed. The
caller is responsible for protecting the input and process memory; other
processes with sufficient permissions might inspect them. The tool accepts
at most 100 distinct database names made from ASCII letters, digits, `_`, `.`,
`-` and `$` (the first character must be a letter, digit or `_`). Names outside
that deliberately narrow set, connection strings and URIs are refused. It
accepts a per-database timeout of 1–600 seconds and a total budget capped at
600 seconds, plus rounding and up to five seconds for child cleanup. Databases not started
when the total budget expires count as `timeout`; `databases_checked` counts
only workers started. Stdin must close within 10 seconds. The PostgreSQL
statement timeout is 60 seconds. Each database runs in a separate child process; the parent discards
child stdout/stderr and reports only aggregate categories (`ok`, `safety`,
`registry`, `read`, `timeout`, `isolation`, `worker`). It does not report
database names, records, passwords, individual failure locations or exception
messages. Output counts reveal the number of databases and overall outcomes.

For each database the probe loads the Odoo registry and attempts a limited
ORM read of IDs in `res.partner`, `res.company`, `ir.module.module`, and
`ir.attachment`. It does not read attachment contents, exercise business
workflows, prove all modules, logins or HTTP work, or validate filenames and
filestore hashes. A passing result is not evidence of application upgrade
readiness or formal PaaS acceptance.

Timeout handling kills the worker's process group; a parent-death signal also
kills the immediate worker if the launcher disappears. Descendants in unusual
kernel states or processes created before the filter cannot be guaranteed to
stop; the disposable container/VM and its cgroup must be torn down on timeout,
crash or cancellation. The script never kills a PID read from the database.

## Synthetic evidence and remaining tests

The opt-in `tests/test_pg17_orm_real.py` creates fresh PG17 and Odoo 18 base
databases on a private Unix socket, installs the socket filter before Odoo
starts, restricts the synthetic PostgreSQL server to Unix-domain sockets,
reads two synthetic databases through the real ORM, and checks failure
classification for an empty database and a privileged database role. On the
development host, unprivileged network namespace creation is denied. The
test-only harness bypasses **only** the namespace precheck for the synthetic
worker while retaining the real seccomp filter; the shipped CLI has no bypass
and refuses on that host. Thus this does not prove a complete end-to-end run
inside a real `--network none` container. Separate tests cover the host refusal,
blocked network socket/listener creation, output redaction and timeout cleanup.

Before any separate future copy exercise, verify the precise Odoo build,
module set and PG role grants in a fresh isolated environment. Independently
restore-test and retain a backup, fence every writer, validate network and
mount boundaries and cancellation cleanup, and agree on handling of sensitive
data. This probe must not be interpreted as testing Supervisor restore, real
attachments, application startup, or PaaS acceptance.
