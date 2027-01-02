"""Workspace-scoped import decisions and durable, chunk-level progress."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
from typing import Callable, Literal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.contact_identity import BLOCKED, contact_key
from app.models import Lead, LeadBatch, WorkflowEvent
from app.models.lead_batch import INCOMPLETE_BATCH_STATUSES
from app.services.contacts import apply_preference, invalidate_rankings, lock_contacts, suppression_map
from app.services.csv_ingestion import CleanedLead

DuplicatePolicy = Literal["skip", "merge"]
_CHECKPOINT = "csv_upload_checkpoint"


class ImportConflict(Exception):
    """Another request has advanced or completed this import."""


@dataclass
class Progress:
    inserted_rows: int = 0
    skipped_rows: int = 0
    merged_rows: int = 0
    duplicate_rows: int = 0

    @property
    def valid_rows(self) -> int:
        return self.inserted_rows + self.skipped_rows + self.merged_rows


def committed_progress(session: Session, batch_id: UUID) -> Progress:
    data = session.scalar(
        select(WorkflowEvent.event_data)
        .where(WorkflowEvent.batch_id == batch_id, WorkflowEvent.event_type == _CHECKPOINT)
        .order_by(WorkflowEvent.created_at.desc(), WorkflowEvent.id.desc()).limit(1)
    )
    if data:
        # The event hook can add actor metadata alongside our counters.
        return Progress(**{f.name: data[f.name] for f in fields(Progress)})
    # Old, interrupted imports predate skip/merge and only inserted rows.
    count = session.scalar(select(func.count()).select_from(Lead).where(Lead.batch_id == batch_id))
    return Progress(inserted_rows=count or 0)


def lock_import(session: Session, batch_id: UUID, expected: Progress) -> LeadBatch:
    """Serialize duplicate checks and reject overlapping retries before writing."""
    lock_contacts(session)
    batch = session.get(LeadBatch, batch_id, populate_existing=True)
    if (not batch or batch.status not in INCOMPLETE_BATCH_STATUSES
            or committed_progress(session, batch_id) != expected):
        raise ImportConflict()
    return batch


def row_key(row: CleanedLead) -> str:
    return contact_key(company_name=row.company_name, website=row.website,
                       contact_name=row.contact_name, contact_email=row.contact_email)


def _merge(session: Session, batch_id: UUID, target: Lead, row: CleanedLead) -> None:
    changed: list[str] = []
    for name in ("website", "industry", "contact_name", "contact_email",
                 "contact_title", "company_size", "location", "source"):
        value = getattr(row, name)
        if value and not getattr(target, name):
            setattr(target, name, value)
            changed.append(name)
    extra = target.cleaned_data or {}
    additions = {k: v for k, v in (row.cleaned_data or {}).items() if not extra.get(k)}
    if additions:
        target.cleaned_data = {**extra, **additions}
        changed.append("cleaned_data")
    if changed:
        invalidate_rankings(session, target)
        session.add(WorkflowEvent(batch_id=batch_id, lead_id=target.id,
                                  event_type="lead_merged", event_data={"fields": changed}))


def write_chunk(
    session: Session,
    batch_id: UUID,
    rows: list[CleanedLead],
    policy: DuplicatePolicy | None,
    progress: Progress,
    lead_kwargs: Callable[[UUID, CleanedLead], dict],
) -> Progress:
    lock_import(session, batch_id, progress)
    result = replace(progress)
    keys = [row_key(row) for row in rows]
    matches: dict[str, Lead] = {}
    holds = suppression_map(session, keys)
    # Legacy imports may contain several records for one person. Fill blanks
    # only on the oldest visible lead. Opt-outs always apply to every match.
    stmt = (select(Lead).where(Lead.contact_key.in_(keys)).order_by(Lead.created_at, Lead.id)
            .with_for_update())
    for lead in session.scalars(stmt):
        matches.setdefault(lead.contact_key, lead)
        if lead.status in BLOCKED and lead.contact_key not in holds:
            holds[lead.contact_key] = apply_preference(session, lead, lead.status)

    pending: dict[str, list[Lead]] = {}
    for row, key in zip(rows, keys):
        target = matches.get(key)
        if target is not None:
            result.duplicate_rows += 1
        if target is None or policy is None:
            # Omitting policy keeps the existing separate-batch API contract.
            target = Lead(id=uuid4(), contact_key=key, **lead_kwargs(batch_id, row))
            session.add(target)
            pending.setdefault(key, []).append(target)
            matches.setdefault(key, target)
            result.inserted_rows += 1
        elif policy == "merge":
            _merge(session, batch_id, target, row)
            result.merged_rows += 1
        else:
            result.skipped_rows += 1
        # Never skip a hold, even in a rejected duplicate. The SQL update in
        # apply_preference cannot see any unflushed siblings in this chunk.
        if key in holds:
            target.status = holds[key]
        elif row.status in BLOCKED:
            holds[key] = apply_preference(session, target, row.status)
            for sibling in pending.get(key, []):
                sibling.status = holds[key]

    # Skips and merges consume input without inserting leads. Commit the
    # exact input cursor and outcome together so a crash cannot replay them.
    session.add(WorkflowEvent(batch_id=batch_id, event_type=_CHECKPOINT, event_data=asdict(result)))
    session.commit()
    return result
