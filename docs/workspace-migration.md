# Moving the shared database to private workspaces

Revision `0016_private_workspaces` preserves the existing 19 business tables under the all-zero archive UUID. Identity tables remain global. Existing accounts start with private workspaces keyed by their user IDs. Historical editor names, job creators and reviewer labels do not establish ownership. Keep the archive restricted to maintenance personnel. Review ownership separately before moving any related records.

Old guest cookies receive a sign-in response because the former shared demo did not create a private provisioning record. Starting a fresh demo creates a private workspace. The migration leaves identity rows and session history untouched.

## What the PostgreSQL snapshot protects

With all writers stopped, 0016 locks the business tables and fails before copying anything if a job is queued, pending or running. Let active work finish under the original release, then stop its workers. Investigate stuck jobs individually. Never change job statuses solely to clear this check.

The migration role needs schema creation rights and enough space for a full logical copy, its primary keys, the live workspace indexes and transaction logs. The migration creates `gtmflow_pre_0016` outside the application search path. It restricts schema access to the owner, revokes public access, and copies each business table before changing the live schema. Users, session tokens, login throttles and verification codes are excluded. Business copies still contain sensitive customer data. Database administrators and the owning role can access them. Keep the schema off the application search path and restrict those roles.

The migration checks every original key and column, including references between rows. It checks each table's row count, ensures the live rows have the archive owner, then compares the data again. A discrepancy aborts the transaction. The Alembic log reports only the number of tables and aggregate original, snapshot and archive row counts. Confirm that all three totals agree and the upgrade actually committed. A failure rolls back a newly created snapshot along with the attempted upgrade.

The copy survives a downgrade. Re-upgrading reuses it only when both the schema and its data still match. If the source changed after rollback, stop and reconcile. Retain the earlier snapshot separately under a new restricted name before a new migration attempt. The migration never overwrites a conflicting snapshot.

**This is a same-database recovery copy.** It can help recover business rows after an application mistake. Losing the database or volume, a privileged deletion or storage corruption can also destroy the copy. It contains neither a standalone schema definition nor authentication records. An independent, tested backup or provider restore point provides broader protection. If unavailable, record this remaining risk before cutover. No customer rows leave PostgreSQL during the snapshot.

## Rehearse on a restored copy

1. Rehearse on an isolated PostgreSQL database. Prefer restoring a recent independent backup when available. Otherwise use representative synthetic records from the migration tests and record that live backup restoration remains unverified. Confirm the connection points to the copy. Leave the application, workers and integrations off. Use the same PostgreSQL major version and a compatible client. Measure migration duration, index growth and available storage.
2. Run from `backend/` with dependencies installed and `DATABASE_URL` set securely to the copy. Confirm the starting revision is `0015_profile_based_ranking`. Use a private working directory outside the repository for the reports.

```bash
set -eu
umask 077
reports=$(mktemp -d)
python -m alembic current
python -m scripts.workspace_snapshot > "$reports/before.json"
python -m alembic upgrade 0016_private_workspaces
python -m scripts.workspace_snapshot > "$reports/after.json"
diff -u "$reports/before.json" "$reports/after.json"
python -m alembic upgrade head
python -m alembic check
```

3. Expect an empty diff. The read-only snapshot streams every original column in primary-key order, including approvals, delivery keys, unresolved outcomes, jobs, and identity rows. It compares per-table counts and digests and rejects non-archive rows after upgrade. Do this **before** any new sessions or writes. Stop on any discrepancy. Keep integration webhooks disconnected for synthetic smoke tests on the copy.
4. Rehearse rollback on the copy before letting any users in. Run `python -m alembic downgrade 0015_profile_based_ranking`, repeat the snapshot and compare with the original. Reapply the upgrade and verify again. Run `python -m pytest -q tests/test_seller_profile_migration.py tests/test_workspace_migration.py` separately. The test suite requires a disposable database and can drop tables if `TEST_DATABASE_URL` is set.

The comparison runs at revision 0016, before 0017 adds contact digests and the workspace suppression list. For databases already at 0016, back up and rehearse the upgrade to head directly. Check for zero rows with a missing `leads.contact_key`, verify pre-existing opt-outs also block matching leads in the same workspace, and confirm the archive keeps its original statuses. Revision 0017 prevents downgrades that would discard private contact holds or restore deleted, archived or outdated leads to active use.

## Cut over

Put the service in maintenance mode. Stop new requests and imports, drain queued and running jobs, then stop all application, worker and maintenance processes. Record pending or unknown deliveries for manual review. Never replay them as a migration step. Check the available independent recovery options. Repeat the snapshot, upgrade and comparison above against the intended database. The migration takes exclusive table locks.

Deploy the compatible API and worker together. Before restoring public traffic, verify two separate test accounts see only their own imports and profiles and a guest sees only sample records. Confirm delivery history and jobs remain isolated. Monitor worker failures and workspace errors. Keep the backup and reports under the database's retention controls.

## Roll back safely

Before any private writes, keep the service closed, downgrade as rehearsed, verify the original snapshot and restore the previous application versions. Keep public access disabled while running the shared version. If the migration failed, confirm the actual revision before attempting recovery. Restore to a separate database if necessary and validate it before switching connections.

Once private data exists, downgrade refuses to merge it into a shared database. Stop writes, back up the current database and repair forward. If a restore is necessary, retain both copies and reconcile post-cutover changes and delivery outcomes before resuming. Never discard records or remove the guard to force a rollback.

To rehearse business-row recovery, use a disposable copy with the original identity rows, schema revision 0015 and empty business tables. Restore from the snapshot into matching tables in foreign-key order, beginning with parent tables. Preserve the original keys and keep constraints enabled. Compare the result with the original reconciliation report before enabling any services. The PostgreSQL test in `backend/tests/test_workspace_migration.py` exercises this round trip, deliberate content mismatches and a repeated upgrade without replacing the snapshot.
