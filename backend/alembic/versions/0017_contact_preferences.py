"""Index contact identity, archive leads and persist workspace opt-outs."""
from datetime import datetime, timezone
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

from app.core.contact_identity import BLOCKED, contact_key, normalize_status

revision = "0017_contact_preferences"
down_revision = "0016_private_workspaces"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("leads", sa.Column("contact_key", sa.String(64), nullable=True))
    for column in ("archived_at", "deleted_at", "ranking_changed_at"):
        op.add_column("leads", sa.Column(column, sa.DateTime(timezone=True), nullable=True))
    holds = op.create_table(
        "contact_suppressions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("contact_key", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "contact_key", name="uq_suppression_workspace_key"),
    )
    op.create_index("ix_contact_suppressions_workspace_id", holds.name, ["workspace_id"])

    bind = op.get_bind()
    leads = sa.table("leads", sa.column("id", sa.Uuid()), sa.column("workspace_id", sa.Uuid()),
                     *(sa.column(name, sa.String()) for name in
                       ("company_name", "website", "contact_name", "contact_email", "status", "contact_key")))
    select = sa.select(leads).order_by(leads.c.id)
    changed = leads.update().where(leads.c.id == sa.bindparam("row_id")).values(contact_key=sa.bindparam("identity"))
    blocked = {}
    for page in bind.execute(select.execution_options(yield_per=500)).mappings().partitions(500):
        updates = []
        for row in page:
            key = contact_key(company_name=row["company_name"], website=row["website"],
                              contact_name=row["contact_name"], contact_email=row["contact_email"])
            updates.append({"row_id": row["id"], "identity": key})
            if row["status"] not in {"pushed", "outreach_approved", "outreach_rejected", "new"}:
                status = normalize_status(row["status"])
                if status in BLOCKED:
                    blocked.setdefault((row["workspace_id"], key), status)
        bind.execute(changed, updates)
    op.create_index("ix_leads_contact_key", "leads", ["contact_key"])
    now = datetime.now(timezone.utc)
    for (workspace, key), status in blocked.items():
        bind.execute(holds.insert().values(id=uuid4(), workspace_id=workspace, contact_key=key,
                                           status=status, created_at=now))
        # Keep historical dispositions in the archive byte-for-byte intact.
        if workspace.int:
            bind.execute(leads.update().where(
                leads.c.workspace_id == workspace, leads.c.contact_key == key,
                leads.c.status.not_in(BLOCKED),
            ).values(status=status))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("LOCK TABLE leads, contact_suppressions IN ACCESS EXCLUSIVE MODE")
    if (bind.execute(sa.text("SELECT 1 FROM leads WHERE archived_at IS NOT NULL OR deleted_at IS NOT NULL "
                             "OR ranking_changed_at IS NOT NULL LIMIT 1")).first()
            or bind.execute(sa.text("SELECT 1 FROM contact_suppressions WHERE workspace_id != "
                                    "'00000000000000000000000000000000' LIMIT 1")).first()):
        raise RuntimeError("Cannot downgrade while private holds, changed rankings or hidden leads exist.")
    op.drop_table("contact_suppressions")
    op.drop_index("ix_leads_contact_key", table_name="leads")
    with op.batch_alter_table("leads") as batch:
        for column in ("archived_at", "deleted_at", "ranking_changed_at", "contact_key"):
            batch.drop_column(column)
