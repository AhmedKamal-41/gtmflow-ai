"""Current outreach eligibility. The worker checks again immediately before drafting."""
from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from sqlalchemy import case, func, select, true
from sqlalchemy.orm import Session

from app.jobs.queue import JobError
from app.models import AIOutput, Lead, LeadBatch, LeadFitScore
from app.models.lead import DISQUALIFIED_STATUSES
from app.models.lead_batch import INCOMPLETE_BATCH_STATUSES
from app.services import fit_queries
from app.services.draft_review import operational_outreach_clause


def has_draft(lead_id):
    return select(AIOutput.id).where(AIOutput.lead_id == lead_id, operational_outreach_clause()).exists()


def draft_eligibility(session: Session, batch_id: UUID, ids: list[UUID] | None,
                      job_type: str | None) -> dict:
    batch = session.get(LeadBatch, batch_id)
    if batch is None:
        raise JobError(404, "Import not found.")
    if ids is not None and len(ids) != len(set(ids)):
        raise JobError(400, "Choose each lead only once.")
    incomplete = batch.status in INCOMPLETE_BATCH_STATUSES
    blocked = true() if incomplete else Lead.status.in_(DISQUALIFIED_STATUSES)
    if job_type == "selected_outreach" or (ids and job_type is None):
        profile = fit_queries.current_ranking_profile(session)
        ranked = select(LeadFitScore.id).where(
            LeadFitScore.lead_id == Lead.id, fit_queries.current_version_clause(profile),
        ).exists()
        blocked = blocked | ~ranked
    bucket = case((blocked, "blocked"), (has_draft(Lead.id), "existing"), else_="eligible")
    where = Lead.batch_id == batch_id
    result = {}
    if ids is None:
        # Return only counts for full imports, regardless of batch size.
        rows = select(bucket.label("bucket")).where(where).subquery()
        counts = dict(session.execute(select(rows.c.bucket, func.count()).group_by(rows.c.bucket)).all())
    else:
        groups = defaultdict(list)
        for lead_id, group in session.execute(select(Lead.id, bucket).where(where, Lead.id.in_(ids))):
            groups[group].append(lead_id)
        counts = {name: len(group) for name, group in groups.items()}
        if sum(counts.values()) != len(ids):
            raise JobError(400, "Every selected lead must belong to this import.")
        result = {name + "_ids": groups[name] for name in ("eligible", "existing", "blocked")}
    return {**result, "total": sum(counts.values()), "eligible_count": counts.get("eligible", 0),
            "existing_drafts": counts.get("existing", 0), "blocked": counts.get("blocked", 0),
            "incomplete": incomplete}
