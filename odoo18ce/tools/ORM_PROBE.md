# Experimental Odoo ORM probe: execution disabled

`pg17_orm_probe.py` is a laboratory draft. **The ORM execution gate is closed
unconditionally:** every worker that reaches it returns `safety` without
connecting to PostgreSQL, importing Odoo, loading addons, or reading records.
There is no configuration or environment override. The CLI therefore cannot
produce an ORM success result in this revision. It is not installed in the
addon, an upgrade hook, or PaaS acceptance. Do not use it on customer data.

## Why the gate is closed

`role_preflight(cursor)` is a testable, conservative SQL check retained for
future development, not an authorization decision and not invoked by the CLI.
It examines all schema CREATE grants and application relations outside the
exact `pg_catalog` and `information_schema` namespaces, including names such as
`pgdata`. It checks table writes, column-level INSERT/UPDATE, sequence writes,
role attributes and memberships, database ownership and CREATE. It also
flags executable `SECURITY DEFINER` or volatile functions outside
`pg_catalog`, including privileges inherited from PUBLIC. This last check is
intentionally conservative and can refuse harmless functions. It does not
revoke or modify privileges. It does not enumerate every possible side effect
or prove role safety: for example, system functions, system views, TEMP,
functions with misleading volatility declarations, nested functions,
extensions, and external code require separate consideration.

A synthetic PG17 test demonstrates that a function declared `IMMUTABLE
SECURITY INVOKER` can take an advisory lock even in a read-only transaction.
Consequently neither the absence of flagged functions nor a read-only
transaction proves harmless execution. Odoo registry loading runs Python addon
code, which may use other connections or Unix sockets, write files, or bypass
an Odoo cursor guard. Addon and database code may read sensitive data; the
intended ORM identity used Odoo's superuser ID. Do not reopen the gate without
an independently reviewed isolation design, stronger privilege controls and
synthetic adversarial evidence for the exact runtime and module set.

## Output and isolation limits

The disabled CLI retains its input validation, namespace/capability checks,
seccomp worker filter, timeout, process-group cleanup, suppressed worker
stdout/stderr and aggregate-only categories. It reads database names and
credentials from stdin and never puts them in command-line arguments. Output
reveals requested and checked database counts and aggregate outcomes. It may
also refuse before starting a worker. Do not treat suppression of this tool's
output as protection against logs, process inspection, filesystem writes,
core dumps or output from any other process. Restrict access to input and
runtime memory; never supply customer secrets to this draft.

`--network none` does not block Unix socket connections or file writes. The
filter permits Unix sockets and cannot authenticate their destinations. If the
gate is ever reconsidered, independent containment must exclude host mounts,
host namespaces, socket proxies, runtime credentials and unintended services;
it must also control PostgreSQL and system logs, scratch files, process
inspection and teardown. A literal no-user-mount container would need PG and
its disposable data copy available inside the same private container
filesystem. PG itself can write its data directory, even with an ORM read-only
role. Retain a separate, independently restore-tested backup and fence writers;
no backup or Supervisor restore assurance is supplied by this tool.

## Synthetic tests

`tests/test_pg17_orm_role_real.py` optionally starts a fresh PG17 on a private
Unix socket and denies IP socket creation in the PG server process using
seccomp. Set `SYNTHETIC_PG17_BIN` to the directory containing `initdb` and
`postgres`, and `SYNTHETIC_PG17_LIB` to the libraries needed by those binaries;
run pytest in a Python environment with psycopg2 and pytest installed. The
test creates synthetic roles, objects and data only. It checks the `pgdata`
schema, column-level writes, callable function grants, and the misleading
function example above. Failures print synthetic identifiers only.

`tests/test_pg17_orm_probe.py` checks the unconditional gate, aggregate output,
network filter and timeout cleanup. Historical Odoo/PG synthetic success from
the earlier draft is not a success of this revision. The old Odoo integration
harness now expects `safety`; when enabled, it uses a test-only bypass of the
network namespace precheck because this host cannot create one. No complete
`--network none` container test on the target HAOS/Odoo image has been shown.
This draft does not verify real addons, attachments, Supervisor restore, Odoo
startup, upgrade readiness or PaaS acceptance.
