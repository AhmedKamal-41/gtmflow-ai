"""Exercise 0016 on synthetic data in the disposable SQLite or PostgreSQL fixture."""
from uuid import uuid4

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa

from app.core.database import Base
from app.core.workspace import ARCHIVE
from app.models import (
    AIOutput, AIOutputReview, BackgroundJob, BackgroundJobItem, IntegrationPush,
    Lead, LeadBatch, SellerProfile, SellerProfileActivation, User,
)
from scripts.workspace_snapshot import snapshot
from tests.test_seller_profile_migration import load_migration


MIGRATION = load_migration("0016_private_workspaces.py")


@pytest.fixture(autouse=True)
def disposable_snapshot(db_engine, monkeypatch):
    """Never use the deployment snapshot name in shared or repeated test runs."""
    name = "test_0016_" + uuid4().hex
    monkeypatch.setattr(MIGRATION, "BACKUP_SCHEMA", name)
    yield
    if db_engine.dialect.name == "postgresql":
        with db_engine.begin() as c:
            c.exec_driver_sql(f"DROP SCHEMA IF EXISTS {name} CASCADE")


def _profile(connection, workspace):
    profile_id = uuid4()
    connection.execute(SellerProfile.__table__.insert(), {
        "id": profile_id, "workspace_id": workspace, "version": 1,
        "profile": {"name": "Synthetic"}, "content_hash": "a" * 64, "editor_label": "reviewer",
    })
    connection.execute(SellerProfileActivation.__table__.insert(), {
        "workspace_id": workspace, "sequence": 1, "seller_profile_id": profile_id,
        "action": "activate", "reviewed_confirmation": True, "demo_acknowledged": False,
        "actor_label": "reviewer",
    })


def test_archive_preserves_ledger_and_job_keys_and_scopes_profile_numbers(db_engine):
    assert MIGRATION.LEGACY == ARCHIVE
    batch, lead, output, job, user = (uuid4() for _ in range(5))
    with db_engine.begin() as c:
        _profile(c, ARCHIVE)
        c.execute(User.__table__.insert(), {"id": user, "username": "reviewer", "password_hash": "!"})
        c.execute(LeadBatch.__table__.insert(), {"id": batch, "source": "csv", "logical_key": "keep"})
        c.execute(Lead.__table__.insert(), {"id": lead, "batch_id": batch, "company_name": "Sample"})
        c.execute(AIOutput.__table__.insert(), {
            "id": output, "lead_id": lead, "output_type": "outreach_email", "content": {"body": "synthetic"},
        })
        c.execute(AIOutputReview.__table__.insert(), {
            "lead_id": lead, "ai_output_id": output, "decision": "approved",
            "reviewer_label": "reviewer", "content_hash": "b" * 64,
        })
        c.execute(IntegrationPush.__table__.insert(), {
            "lead_id": lead, "integration_type": "slack", "payload": {}, "status": "unknown",
            "delivery_key": "keep:1", "approved_output_id": output, "approved_content_hash": "b" * 64,
        })
        c.execute(BackgroundJob.__table__.insert(), {
            "id": job, "batch_id": batch, "job_type": "fit_score", "dedupe_key": "unique-job",
            "created_by_user_id": user, "status": "completed",
        })
        c.execute(BackgroundJobItem.__table__.insert(), {
            "job_id": job, "lead_id": lead, "position": 1, "status": "succeeded",
        })

        context = MigrationContext.configure(c, opts={"target_metadata": Base.metadata})
        with Operations.context(context):
            # Simulate the historical database from a populated archive. The
            # release harness also upgrades the historical PostgreSQL schema.
            expected = snapshot(c, MIGRATION.revision)
            MIGRATION.downgrade()
            assert snapshot(c, MIGRATION.down_revision) == expected
            MIGRATION.upgrade()
            assert snapshot(c, MIGRATION.revision) == expected
            if c.dialect.name == "postgresql":
                name = MIGRATION.BACKUP_SCHEMA
                assert set(sa.inspect(c).get_table_names(schema=name)) == set(MIGRATION.TABLES)
                assert c.exec_driver_sql(f"SELECT id, batch_id FROM {name}.leads").one() == (lead, batch)
                assert c.exec_driver_sql(f"SELECT approved_output_id FROM {name}.integration_pushes").scalar_one() == output
                assert c.exec_driver_sql(f"SELECT job_id, lead_id FROM {name}.background_job_items").one() == (job, lead)
                assert c.exec_driver_sql(f"SELECT dedupe_key FROM {name}.background_jobs").scalar_one() == "unique-job"
                MIGRATION.downgrade()
                assert snapshot(c, MIGRATION.down_revision) == expected
                # Rehearse data recovery in this disposable fixture at the
                # original schema revision. Identity rows remain untouched.
                order = [t.name for t in Base.metadata.sorted_tables if t.name in MIGRATION.TABLES]
                for table in reversed(order):
                    c.exec_driver_sql(f"DELETE FROM {table}")
                for table in order:
                    c.exec_driver_sql(f"INSERT INTO {table} SELECT * FROM {name}.{table}")
                assert snapshot(c, MIGRATION.down_revision) == expected
                MIGRATION.upgrade()
                assert snapshot(c, MIGRATION.revision) == expected
            assert compare_metadata(context, Base.metadata) == []
            assert c.scalar(sa.select(BackgroundJob.workspace_id)) == ARCHIVE
            _profile(c, user)
            _profile(c, uuid4())
            with pytest.raises(sa.exc.IntegrityError), c.begin_nested():
                _profile(c, user)
            with pytest.raises(RuntimeError, match="private records"):
                MIGRATION.downgrade()
            assert compare_metadata(context, Base.metadata) == []
            with pytest.raises(RuntimeError, match="non-archive"):
                snapshot(c, MIGRATION.revision)


def test_downgrade_refuses_even_one_private_record_without_profiles(db_engine):
    with db_engine.begin() as c:
        c.execute(LeadBatch.__table__.insert(), {"workspace_id": uuid4(), "name": "private"})
        with Operations.context(MigrationContext.configure(c)):
            with pytest.raises(RuntimeError, match="lead_batches contains private records"):
                MIGRATION.downgrade()
        assert all("workspace_id" in {col["name"] for col in sa.inspect(c).get_columns(table)}
                   for table in MIGRATION.TABLES)


def test_0016_stops_before_any_ddl_for_unfinished_jobs(db_engine):
    with db_engine.begin() as c, Operations.context(MigrationContext.configure(c)):
        c.execute(BackgroundJob.__table__.insert(), {"job_type": "fit_score", "status": "queued"})
        MIGRATION.downgrade()
        for state in ("queued", "pending", "running"):
            c.execute(sa.text("UPDATE background_jobs SET status = :state"), {"state": state})
            with pytest.raises(RuntimeError, match="Pending or running jobs"):
                MIGRATION.upgrade()
            assert c.exec_driver_sql("SELECT status FROM background_jobs").scalar_one() == state
            assert "workspace_id" not in {col["name"] for col in sa.inspect(c).get_columns("leads")}
            if c.dialect.name == "postgresql":
                assert MIGRATION.BACKUP_SCHEMA not in sa.inspect(c).get_schema_names()


def test_0016_detects_archive_count_mismatch(db_engine):
    with db_engine.begin() as c:
        c.execute(LeadBatch.__table__.insert(), {"name": "wrong owner", "workspace_id": uuid4()})
        with pytest.raises(RuntimeError, match="archive count mismatch"):
            MIGRATION._check_archive(c, {"lead_batches": 1})


def test_0016_postgres_detects_changed_rows_and_rejects_conflicting_backup(db_engine, monkeypatch):
    if db_engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL snapshot and transactional DDL")
    with db_engine.begin() as c, Operations.context(MigrationContext.configure(c)):
        c.execute(LeadBatch.__table__.insert(), {"name": "keep"})
        MIGRATION.downgrade()
        original = MIGRATION._check_archive

        def same_count_but_wrong_value(connection, counts):
            connection.exec_driver_sql("UPDATE lead_batches SET name = 'unexpected'")
            return original(connection, counts)

        monkeypatch.setattr(MIGRATION, "_check_archive", same_count_but_wrong_value)
        with pytest.raises(RuntimeError, match="snapshot mismatch"), c.begin_nested():
            MIGRATION.upgrade()
        assert MIGRATION.BACKUP_SCHEMA not in sa.inspect(c).get_schema_names()
        assert c.exec_driver_sql("SELECT name FROM lead_batches").scalar_one() == "keep"
        assert "workspace_id" not in {col["name"] for col in sa.inspect(c).get_columns("lead_batches")}
        monkeypatch.setattr(MIGRATION, "_check_archive", original)
        MIGRATION.upgrade()
        MIGRATION.downgrade()
        c.exec_driver_sql("UPDATE lead_batches SET name = 'later'")
        with pytest.raises(RuntimeError, match="snapshot mismatch"), c.begin_nested():
            MIGRATION.upgrade()
        assert c.exec_driver_sql(f"SELECT name FROM {MIGRATION.BACKUP_SCHEMA}.lead_batches").scalar_one() == "keep"


def test_0017_backfills_scoped_holds_and_refuses_unsafe_downgrade(db_engine):
    from app.models.lead import ContactSuppression

    contacts = load_migration("0017_contact_preferences.py")
    owner, other = uuid4(), uuid4()
    with db_engine.begin() as c:
        context = MigrationContext.configure(c, opts={"target_metadata": Base.metadata})
        with Operations.context(context):
            contacts.downgrade()
            for workspace, statuses in ((owner, ["Do NOT-contact", "new"]), (other, ["new"])):
                batch = uuid4()
                c.execute(LeadBatch.__table__.insert(), {"id": batch, "workspace_id": workspace})
                for status in statuses:
                    c.execute(Lead.__table__.insert(), {
                        "id": uuid4(), "batch_id": batch, "workspace_id": workspace,
                        "company_name": "Test", "contact_email": "SAM@Example.com", "status": status,
                    })
            contacts.upgrade()
            assert compare_metadata(context, Base.metadata) == []
            assert c.execute(sa.select(ContactSuppression.workspace_id, ContactSuppression.status)).all() == [
                (owner, "do_not_contact"),
            ]
            assert c.scalars(sa.select(Lead.status).where(Lead.workspace_id == owner)).all() == [
                "do_not_contact", "do_not_contact",
            ]
            assert c.scalar(sa.select(Lead.status).where(Lead.workspace_id == other)) == "new"
            with pytest.raises(RuntimeError, match="private holds"):
                contacts.downgrade()
            assert compare_metadata(context, Base.metadata) == []
