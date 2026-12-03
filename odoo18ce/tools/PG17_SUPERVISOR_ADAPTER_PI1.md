# Experimental Supervisor backup adapter: synthetic HAOS test

`pg17_supervisor_backup.py` was recovered from the isolated HAOS test VM;
its SHA-256 is `6aae7933e1b11b759b07d47ef000206d5855f05e2412790e1c21e7fac457a041`.
It is an experiment, not a production upgrade or a writer fence. It is not
installed in the addon or connected to automatic startup. It requests an
entire share-folder backup, which can include unrelated applications' data.

On 2026-12-03 the exact file was exercised against Supervisor 2026.11.0 in
the disposable no-external-NIC HAOS VM `haos-pg17-offline`. The target was
the previously created synthetic Odoo 0.4.2 addon `local_pg17_odoo_042`, with
no customer data. The external state was created outside that addon's data.
A separate temporary container initialized the state, observed the addon
stopped, submitted one backup and reconciled the Supervisor response. Job
`bf21d3967a96453cb7dd0e27ceb6951a` and its returned child job tree completed;
backup `0c1402f0` was reported as partial with the addon and entire share.
The adapter returned `job_and_scope_observed`, explicitly reporting both
`fence_verified: false` and `restore_verified: false`. The addon remained
stopped and no job conditions were ignored. A repeated submission using the
same durable state was refused with exit status 1. The Supervisor token was
passed through an in-memory pipe and not recorded in the state or this file.

The adapter checks that an addon is stopped at specific times; it does not
prevent another controller, scheduler or external writer restarting it. A
recorded job is not proof of a consistent or independently restorable backup.
This specific backup has not been restored. Lost replies, actual startup
orchestration, automatic cutover, full migration recovery, custom addons,
permissions, and production storage still need real integration and tests.
Do not use this experimental adapter against a customer installation.
