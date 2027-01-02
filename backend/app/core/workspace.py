"""Solo tenancy. The authoritative workspace key is the authenticated user's UUID.

Requests and job items use a fresh session and an actor set by trusted middleware.
CLI maintenance may inspect the archive outside a request. Pre-migration records
have the reserved all-zero ID and are never adopted on first login.
"""
from uuid import UUID

from sqlalchemy import Uuid, event, select
from sqlalchemy.orm import Mapped, Session, mapped_column, with_loader_criteria

from app.core.actor import current_actor

ARCHIVE = UUID(int=0)


class WorkspaceRecord:
    workspace_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True, default=lambda: ARCHIVE)


@event.listens_for(Session, "do_orm_execute")
def scope_queries(state):
    owner = current_actor().workspace_id
    if owner is None:
        return
    if state.is_select or state.is_update or state.is_delete:
        # Also covers aggregates, aliases, pagination subqueries, session.get()
        # and ORM bulk updates. Apply once per query, including relationship loads.
        state.statement = state.statement.options(with_loader_criteria(
            WorkspaceRecord, lambda row: row.workspace_id == owner,
            include_aliases=True, propagate_to_loaders=False,
        ))
        # Archived/deleted leads and their drafts, reviews, scores and pushes
        # remain available for audited maintenance, outside the active product.
        from app.models import AIOutput, AIOutputReview, IntegrationPush, Lead, LeadFitScore
        active = Lead.deleted_at.is_(None) & Lead.archived_at.is_(None)
        if state.execution_options.get("include_archived"):
            active = Lead.deleted_at.is_(None)
        state.statement = state.statement.options(with_loader_criteria(
            Lead, active, include_aliases=True, propagate_to_loaders=False,
        ))
        if state.is_select:
            visible = select(Lead.id).where(Lead.workspace_id == owner, active).correlate(None)
            for cls in (AIOutput, AIOutputReview, IntegrationPush, LeadFitScore):
                state.statement = state.statement.options(with_loader_criteria(
                    cls, cls.lead_id.in_(visible), include_aliases=True, propagate_to_loaders=False,
                ))


@event.listens_for(Session, "before_flush")
def scope_writes(session, flush_context, instances):
    owner = current_actor().workspace_id
    if owner is None:
        return
    for row in session.new | session.dirty | session.deleted:
        if not isinstance(row, WorkspaceRecord):
            continue
        if row in session.new and row.workspace_id is None:
            row.workspace_id = owner
        if row.workspace_id != owner:
            raise ValueError("Record is outside the active workspace.")
