"""Enqueue, claim and cancel background jobs.

Claiming is a conditional UPDATE, portable across Postgres and SQLite: only a
queued job, or a running job whose lease has expired, matches the WHERE
clause, so two workers can never both claim the same job (on Postgres the
second UPDATE waits for the first and then re-checks the condition).
"""
from __future__ import annotations

import os
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.actor import actor_label, current_actor
from app.core.workspace import ARCHIVE
from app.models import LeadBatch, WorkflowEvent
from app.models.auth import ROLE_GUEST, User
from app.models.background_job import (
    ACTIVE_JOB_STATUSES,
    JOB_CANCELLED,
    JOB_FAILED,
    JOB_QUEUED,
    JOB_RUNNING,
    BackgroundJob,
)

Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


class JobError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _event(session: Session, job: BackgroundJob, event_type: str, **data: Any) -> None:
    # Recovery and crash-loop events run during global polling, before the
    # runner has installed the job's actor. Always use the job's own scope.
    session.add(WorkflowEvent(
        workspace_id=job.workspace_id, batch_id=job.batch_id, event_type=event_type,
        event_data={"job_id": str(job.id), "job_type": job.job_type, **data},
    ))


def enqueue(session: Session, job_type: str, batch_id: UUID, params: dict[str, Any] | None = None,
            *, max_attempts: int = 3, max_item_attempts: int = 3) -> tuple[BackgroundJob, bool]:
    """Queue one job for a batch. Returns (job, created). An identical job
    type already queued or running for the same batch is returned instead
    of queueing a duplicate. The caller commits."""
    from app.jobs.handlers import GUEST_JOB_TYPES, HANDLERS, RETIRED_JOB_TYPES, SELECTION_JOB_TYPES

    if job_type in RETIRED_JOB_TYPES:
        raise JobError(400, f"The '{job_type}' job type was retired. Leads are ranked with 'fit_score' "
                            "against the active seller profile's target customers.")
    handler = HANDLERS.get(job_type)
    if handler is None:
        raise JobError(400, f"Unknown job type '{job_type}'. Known: {', '.join(sorted(set(HANDLERS) - RETIRED_JOB_TYPES))}.")
    actor = current_actor()
    if actor.role == ROLE_GUEST:
        if job_type not in GUEST_JOB_TYPES:
            raise JobError(403, "This action is unavailable in guest mode.")
        # Reset and cleanup take this same lock before checking the queue.
        # Either they see the new job or we see that the old batch is gone.
        guest = session.scalar(select(User.id).where(
            User.id == actor.workspace_id, User.role == ROLE_GUEST, User.is_active.is_(True),
        ).with_for_update())
        if guest is None:
            raise JobError(403, "This guest workspace is no longer available.")
    batch = session.get(LeadBatch, batch_id)
    if batch is None or (actor.workspace_id is not None and batch.workspace_id != actor.workspace_id):
        raise JobError(404, "Batch not found")
    owner_id = UUID(actor.user_id) if actor.user_id else None
    if actor.workspace_id is not None and owner_id != actor.workspace_id:
        raise JobError(403, "Cannot queue work for another workspace.")
    clean = handler.validate_params(params or {})
    if job_type == "generate_outreach":
        from app.models.lead_batch import INCOMPLETE_BATCH_STATUSES

        if batch.status in INCOMPLETE_BATCH_STATUSES:
            raise JobError(409, "Finish this import before preparing drafts.")
    if job_type in SELECTION_JOB_TYPES:
        from app.jobs.handlers import validate_assistant_selection

        validate_assistant_selection(session, batch_id, clean)
        # Each selected lead gets one provider attempt in this user-confirmed job.
        max_item_attempts = 1
    key = f"{job_type}:{batch_id}"
    existing = session.scalar(select(BackgroundJob).where(BackgroundJob.dedupe_key == key))
    if existing is not None:
        if (job_type in SELECTION_JOB_TYPES or job_type == "generate_outreach") and existing.params != clean:
            raise JobError(409, "Another draft job with different options is active for this import. Wait or cancel it first.")
        return existing, False
    job = BackgroundJob(workspace_id=batch.workspace_id, job_type=job_type, batch_id=batch_id,
                        params=clean, status=JOB_QUEUED,
                        dedupe_key=key, attempts=0, max_attempts=max_attempts,
                        max_item_attempts=max_item_attempts, counts={}, cancel_requested=False,
                        created_by=actor_label(), created_by_user_id=owner_id)
    session.add(job)
    try:
        session.flush()
    except IntegrityError:  # a concurrent request queued the same job first
        session.rollback()
        existing = session.scalar(select(BackgroundJob).where(BackgroundJob.dedupe_key == key))
        if existing is None:
            raise
        if (job_type in SELECTION_JOB_TYPES or job_type == "generate_outreach") and existing.params != clean:
            raise JobError(409, "Another draft job with different options is active for this import. Wait or cancel it first.")
        return existing, False
    _event(session, job, "job_enqueued", params=clean)
    return job, True


def _claimable(now: datetime, job_id: UUID | None):
    available = or_(
        BackgroundJob.status == JOB_QUEUED,
        and_(BackgroundJob.status == JOB_RUNNING, BackgroundJob.lease_expires_at < now),
    )
    if job_id is not None:
        # Direct, by-ID recovery may close an old job as failed. The runner
        # independently validates ownership before executing any handler.
        return and_(available, BackgroundJob.id == job_id)
    # Poll across users, but never take over pre-isolation imports or jobs
    # whose recorded requester does not own the assigned workspace.
    return and_(available, BackgroundJob.workspace_id != ARCHIVE,
                BackgroundJob.created_by_user_id == BackgroundJob.workspace_id)


def claim_next(session: Session, worker_id: str, lease_seconds: float, *, clock: Clock = utcnow,
               job_id: UUID | None = None) -> BackgroundJob | None:
    """Claim the oldest claimable job (or `job_id`), committing the claim.
    A job reclaimed after an expired lease is recorded as recovered; one
    claimed more than `max_attempts` times fails as a crash loop."""
    while True:
        now = clock()
        claimable = _claimable(now, job_id)
        query = select(BackgroundJob.id, BackgroundJob.status, BackgroundJob.lease_owner).where(claimable)
        candidates = session.execute(query.order_by(BackgroundJob.created_at, BackgroundJob.id).limit(10)).all()
        session.rollback()
        if not candidates:
            return None
        for cid, previous_status, previous_owner in candidates:
            result = session.execute(
                update(BackgroundJob)
                .where(BackgroundJob.id == cid, claimable)
                .values(status=JOB_RUNNING, lease_owner=worker_id,
                        lease_expires_at=now + timedelta(seconds=lease_seconds), heartbeat_at=now,
                        attempts=BackgroundJob.attempts + 1)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                session.rollback()
                continue
            job = session.get(BackgroundJob, cid, populate_existing=True)
            if job.started_at is None:
                job.started_at = now
            if job.attempts > job.max_attempts:
                job.status, job.finished_at, job.dedupe_key = JOB_FAILED, now, None
                job.lease_owner = job.lease_expires_at = None
                job.last_error = f"crash_loop: claimed {job.attempts} times (max {job.max_attempts})"
                _event(session, job, "job_failed", error=job.last_error, counts=job.counts)
                session.commit()
                break  # look for another job
            if previous_status == JOB_RUNNING:
                _event(session, job, "job_recovered", previous_owner=previous_owner, attempt=job.attempts)
            session.commit()
            return job
        else:
            return None


def request_cancel(session: Session, job: BackgroundJob, *, clock: Clock = utcnow) -> BackgroundJob:
    """A queued job is cancelled at once; a running one stops before its
    next item (items already done stay done). The caller commits."""
    if job.status not in ACTIVE_JOB_STATUSES:
        raise JobError(409, f"Job is already {job.status}.")
    job.cancel_requested = True
    if job.status == JOB_QUEUED:
        job.status, job.finished_at, job.dedupe_key = JOB_CANCELLED, clock(), None
        _event(session, job, "job_cancelled", counts=job.counts)
    return job
