"""Read-only 0015/0016 reconciliation. Run with all writers stopped.

Prints counts and digests, never customer rows. Compare the two JSON files
before reopening access. See docs/workspace-migration.md.
"""
from hashlib import sha256
import json
from pathlib import Path
from uuid import UUID

from alembic.config import Config
from alembic.script import ScriptDirectory
import sqlalchemy as sa


def snapshot(connection, revision: str) -> dict:
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    migration = ScriptDirectory.from_config(cfg).get_revision("0016_private_workspaces").module
    if revision not in (migration.down_revision, migration.revision):
        raise RuntimeError("Expected revision 0015 or 0016 for workspace reconciliation.")
    tables = sa.MetaData()
    tables.reflect(bind=connection, only=(*migration.TABLES, "users", "user_sessions",
                                           "login_throttles", "email_verifications"))
    results = {}
    for table in tables.sorted_tables:
        scoped = revision == migration.revision and table.name in migration.TABLES
        if ("workspace_id" in table.c) != scoped:
            raise RuntimeError(f"Unexpected workspace schema for {table.name}.")
        if scoped and (table.c.workspace_id.nullable or table.c.workspace_id.server_default is not None):
            raise RuntimeError(f"{table.name} does not require an explicit workspace.")
        statement = sa.select(table).order_by(*table.primary_key.columns).execution_options(yield_per=500)
        digest = sha256()
        count = 0
        for row in connection.execute(statement).mappings():
            values = dict(row)
            if scoped and UUID(str(values.pop("workspace_id"))) != migration.LEGACY:
                raise RuntimeError(f"{table.name} contains a non-archive record. Stop and investigate.")
            digest.update(json.dumps(values, sort_keys=True, default=str).encode("utf-8") + b"\n")
            count += 1
        results[table.name] = {"count": count, "sha256": digest.hexdigest()}
    return results


if __name__ == "__main__":
    from app.core.config import settings

    engine = sa.create_engine(settings.database_url)
    with engine.connect() as connection:
        if connection.dialect.name == "postgresql":
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            connection.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
        elif connection.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA query_only=ON")
            connection.exec_driver_sql("BEGIN")
        revision = connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
        print(json.dumps(snapshot(connection, revision), sort_keys=True, indent=2))
