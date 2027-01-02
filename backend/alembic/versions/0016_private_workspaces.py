"""Quarantine the shared dataset and require an explicit workspace on new rows.

Run online with the API and workers stopped. See docs/workspace-migration.md.
"""
import logging
from uuid import UUID

from alembic import op
import sqlalchemy as sa

revision = "0016_private_workspaces"
down_revision = "0015_profile_based_ranking"
branch_labels = None
depends_on = None

# Freeze the migration's scope independently of future ORM changes. Identity
# tables remain global. Historical actor and editor labels are not ownership.
LEGACY = UUID(int=0)
BACKUP_SCHEMA = "gtmflow_pre_0016"
BACKUP_MARKER = "GTMFlow 0016 business snapshot v1"
LOG = logging.getLogger("alembic.runtime.migration")
TABLES = (
    "source_snapshots", "company_identities", "import_runs", "lead_batches",
    "leads", "lead_scores", "seller_profiles", "seller_profile_activations",
    "lead_fit_scores", "ai_outputs", "ai_output_reviews", "integration_pushes",
    "workflow_events", "split_manifests", "company_split_assignments",
    "annotation_candidates", "training_annotations", "background_jobs",
    "background_job_items",
)
PROFILE_KEYS = {
    "seller_profiles": ("version", "uq_seller_profiles_workspace_version"),
    "seller_profile_activations": ("sequence", "uq_seller_activations_workspace_sequence"),
}
NAMING = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def _prepare():
    if op.get_context().as_sql:
        raise RuntimeError("Workspace migration requires an online connection for data and constraint checks.")
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        # SQLite batch operations recreate referenced tables. The Alembic
        # connection normally has FK enforcement off. Verify all links below.
        if bind.exec_driver_sql("PRAGMA foreign_keys").scalar():
            raise RuntimeError("Use a dedicated SQLite migration connection with foreign_keys off.")
        if not bind.connection.driver_connection.in_transaction:
            bind.exec_driver_sql("BEGIN IMMEDIATE")
    return bind


def _check_links(bind) -> None:
    if bind.dialect.name == "sqlite" and bind.exec_driver_sql("PRAGMA foreign_key_check").first():
        raise RuntimeError("Workspace migration found an invalid foreign key. Restore and investigate.")


def _preflight(bind) -> dict[str, int]:
    if bind.dialect.name == "postgresql":
        # No enqueues, claims or other changes between the check, the copy
        # and the archive reconciliation. Locks last to transaction end.
        bind.exec_driver_sql(f"LOCK TABLE {', '.join(TABLES)} IN ACCESS EXCLUSIVE MODE")
        bind.exec_driver_sql("LOCK TABLE users IN SHARE MODE")
    if bind.exec_driver_sql(
        "SELECT 1 FROM background_jobs WHERE status IN ('queued', 'pending', 'running') LIMIT 1"
    ).first():
        raise RuntimeError("Pending or running jobs must finish before workspace migration. No jobs were moved.")
    return {name: bind.exec_driver_sql(f"SELECT count(*) FROM {name}").scalar_one() for name in TABLES}


def _key(name: str) -> str:
    return "version" if name == "split_manifests" else "id"


def _verify_copy(bind, counts: dict[str, int], *, archived: bool) -> int:
    """Compare all original columns, including every primary and foreign key."""
    total = 0
    original = "to_jsonb(src) - 'workspace_id'" if archived else "to_jsonb(src)"
    for name, expected in counts.items():
        copied = f"{BACKUP_SCHEMA}.{name}"
        key = _key(name)
        rows = bind.exec_driver_sql(f"SELECT count(*) FROM {copied}").scalar_one()
        if rows != expected or bind.exec_driver_sql(
            f"SELECT 1 FROM {name} AS src FULL JOIN {copied} AS saved ON src.{key} = saved.{key} "
            f"WHERE src.{key} IS NULL OR saved.{key} IS NULL "
            f"OR ({original}) IS DISTINCT FROM to_jsonb(saved) LIMIT 1"
        ).first():
            raise RuntimeError(f"Pre-0016 snapshot mismatch for {name}. Stop and reconcile before retrying.")
        total += rows
    return total


def _snapshot(bind, counts: dict[str, int]) -> int:
    """Create one persistent, private PostgreSQL copy. Never replace a previous snapshot."""
    schema = BACKUP_SCHEMA
    exists = bind.execute(sa.text(
        "SELECT 1 FROM pg_namespace WHERE nspname = :schema"
    ), {"schema": schema}).first()
    if not exists:
        bind.exec_driver_sql(f"CREATE SCHEMA {schema}")
        bind.exec_driver_sql(f"REVOKE ALL ON SCHEMA {schema} FROM PUBLIC")
        bind.exec_driver_sql(f"COMMENT ON SCHEMA {schema} IS '{BACKUP_MARKER}'")
    protected = bind.execute(sa.text("""
        SELECT 1 FROM pg_namespace n
        WHERE n.nspname = :schema AND n.nspowner = current_user::regrole
          AND obj_description(n.oid, 'pg_namespace') = :marker
          AND NOT n.nspname = ANY(current_schemas(true))
          AND NOT EXISTS (
            SELECT 1 FROM aclexplode(COALESCE(n.nspacl, acldefault('n', n.nspowner))) acl
            WHERE acl.grantee <> n.nspowner
          )
    """), {"schema": schema, "marker": BACKUP_MARKER}).first()
    if not protected:
        raise RuntimeError("Pre-0016 snapshot schema is unrecognized, accessible to other roles or on the search path.")
    if not exists:
        for name in TABLES:
            bind.exec_driver_sql(f"CREATE TABLE {schema}.{name} AS TABLE {name}")
            bind.exec_driver_sql(f"ALTER TABLE {schema}.{name} ADD PRIMARY KEY ({_key(name)})")
        bind.exec_driver_sql(f"REVOKE ALL ON ALL TABLES IN SCHEMA {schema} FROM PUBLIC")
    tables = bind.execute(sa.text("""
        SELECT c.relname, c.relkind = 'r' AND c.relpersistence = 'p'
            AND c.relowner = current_user::regrole AND NOT c.relrowsecurity AS trusted
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema AND c.relkind <> 'i'
    """), {"schema": schema}).all()
    if {name for name, _ in tables} != set(TABLES) or not all(trusted for _, trusted in tables):
        raise RuntimeError("Pre-0016 snapshot table set or ownership is unexpected. Existing data was not replaced.")
    bind.exec_driver_sql(f"LOCK TABLE {', '.join(schema + '.' + t for t in TABLES)} IN ACCESS EXCLUSIVE MODE")
    return _verify_copy(bind, counts, archived=False)


def _check_archive(bind, counts: dict[str, int]) -> int:
    total = 0
    for name, expected in counts.items():
        rows = sa.table(name, sa.column("workspace_id", sa.Uuid()))
        recorded, archived = bind.execute(sa.select(
            sa.func.count(), sa.func.count().filter(rows.c.workspace_id == LEGACY)
        ).select_from(rows)).one()
        if recorded != expected or archived != expected:
            raise RuntimeError(f"Workspace archive count mismatch for {name}. Stop and investigate.")
        total += archived
    return total


def upgrade() -> None:
    bind = _prepare()
    counts = _preflight(bind)
    users = sa.table("users", sa.column("id", sa.Uuid()))
    if bind.execute(sa.select(users.c.id).where(users.c.id == LEGACY)).first():
        raise RuntimeError("An account already uses the reserved legacy UUID. Resolve this before upgrading.")

    # 0007's original version constraint was unnamed. PostgreSQL installations
    # can have a server-generated name, SQLite can have no name at all.
    previous = {}
    inspector = sa.inspect(bind)
    for table, (key, _) in PROFILE_KEYS.items():
        matches = [c for c in inspector.get_unique_constraints(table) if c["column_names"] == [key]]
        if len(matches) != 1:
            raise RuntimeError(f"Expected exactly one unique constraint on {table}.{key}.")
        previous[table] = matches[0]["name"] or f"uq_{table}_{key}"

    postgres = bind.dialect.name == "postgresql"
    if postgres:
        copied = _snapshot(bind, counts)
    for table in TABLES:
        # Add first, then remove the temporary default in a separate step.
        # PostgreSQL can backfill a constant without rewriting the table.
        # SQLite must see the populated column before Alembic copies the rows.
        op.add_column(table, sa.Column("workspace_id", sa.Uuid(), nullable=False, server_default=LEGACY.hex))
        with op.batch_alter_table(table, naming_convention=NAMING) as batch:
            batch.alter_column("workspace_id", existing_type=sa.Uuid(), existing_nullable=False, server_default=None)
            if table in PROFILE_KEYS:
                key, name = PROFILE_KEYS[table]
                batch.drop_constraint(previous[table], type_="unique")
                batch.create_unique_constraint(name, ["workspace_id", key])
        op.create_index(f"ix_{table}_workspace_id", table, ["workspace_id"])
    _check_links(bind)
    archived = _check_archive(bind, counts)
    if postgres:
        _verify_copy(bind, counts, archived=True)
        LOG.info("0016 verified all original keys and values, tables=%d original_rows=%d snapshot_rows=%d archive_rows=%d",
                 len(TABLES), sum(counts.values()), copied, archived)


def downgrade() -> None:
    bind = _prepare()
    # Check *all* tables before changing any schema. An old application would
    # expose even a single private record to the entire shared workspace.
    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql(f"LOCK TABLE {', '.join(TABLES)} IN ACCESS EXCLUSIVE MODE")
    for table in TABLES:
        rows = sa.table(table, sa.column("workspace_id", sa.Uuid()))
        private = sa.select(rows.c.workspace_id).where(rows.c.workspace_id != LEGACY).limit(1)
        if bind.execute(private).first():
            raise RuntimeError(f"Cannot remove workspace isolation: {table} contains private records.")

    for table in reversed(TABLES):
        op.drop_index(f"ix_{table}_workspace_id", table_name=table)
        with op.batch_alter_table(table) as batch:
            if table in PROFILE_KEYS:
                key, name = PROFILE_KEYS[table]
                batch.drop_constraint(name, type_="unique")
                batch.create_unique_constraint(f"uq_{table}_{key}", [key])
            batch.drop_column("workspace_id")
    _check_links(bind)
