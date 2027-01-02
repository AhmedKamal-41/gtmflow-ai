"""Disposable guest data. The caller owns the transaction in every operation."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.actor import Actor, current_actor, reset_actor, set_actor
from app.core.database import Base
from app.core.workspace import ARCHIVE
from app.models import BackgroundJob, SellerProfile, SellerProfileActivation, User, UserSession, WorkflowEvent
from app.models.auth import CREATED_VIA_GUEST, ROLE_GUEST
from app.models.background_job import ACTIVE_JOB_STATUSES
from app.services.ai_generation import generate_outreach_for_lead
from app.services.demo import seed_sample_batch
from app.services.fit_scoring import score_leads
from app.services.seller_profiles import GTMFLOW_DEMO_PROFILE, profile_content_hash


class DemoBusy(Exception):
    pass


class DemoUnavailable(Exception):
    pass


def _seed(session: Session, guest: User) -> int:
    # Guest identity forces the offline generator, including on servers that
    # provide a paid model for signed-in operators. No approval or push here.
    context = set_actor(Actor("system:guest-demo", str(guest.id), ROLE_GUEST, guest.id))
    try:
        content = GTMFLOW_DEMO_PROFILE.model_dump(mode="json")
        seller = SellerProfile(version=1, profile=content, content_hash=profile_content_hash(content),
                               editor_label="system:guest-demo")
        session.add(seller)
        session.flush()
        # Synthetic activation is not a review or acknowledgement by a person.
        session.add(SellerProfileActivation(
            sequence=1, seller_profile_id=seller.id, seller_profile_version=1,
            content_hash=seller.content_hash, action="activate", reviewed_confirmation=False,
            demo_acknowledged=False, actor_label="system:guest-demo",
        ))
        batch, leads = seed_sample_batch(session)
        ranked = score_leads(session, leads, persist=True)
        hot = [lead for lead, score, _ in ranked if score and score.priority == "Hot"]
        if (len(leads) != 10 or len(hot) != 2 or any(error or not score for _, score, error in ranked)):
            raise DemoUnavailable("Sample leads could not be ranked.")
        batch.status = "scored"
        generate_outreach_for_lead(session, hot[-1])
        session.add(WorkflowEvent(batch_id=batch.id, event_type="guest_demo_prepared",
                                  event_data={"seller_profile_id": str(seller.id)}))
        session.flush()
        return len(leads)
    finally:
        reset_actor(context)


def provision_guest(session: Session, guest: User) -> int:
    if guest.role != ROLE_GUEST or guest.created_via != CREATED_VIA_GUEST or not guest.id or guest.id == ARCHIVE:
        raise PermissionError("Only provision a new guest.")
    return _seed(session, guest)


def _clear(session: Session, owner: UUID) -> None:
    # Both callers obtain a guest row lock first. Use explicit ownership on
    # every Core DELETE, including when running outside request middleware.
    if not owner or owner == ARCHIVE:
        raise PermissionError("Cannot clear the archive.")
    for table in reversed(Base.metadata.sorted_tables):
        if "workspace_id" in table.c:
            session.execute(table.delete().where(table.c.workspace_id == owner))


def reset_guest(session: Session) -> int:
    actor = current_actor()
    if actor.role != ROLE_GUEST or not actor.workspace_id:
        raise PermissionError("Only guests may reset a sample workspace.")
    guest = session.scalar(select(User).where(
        User.id == actor.workspace_id, User.role == ROLE_GUEST, User.created_via == CREATED_VIA_GUEST,
        User.is_active.is_(True),
    ).with_for_update())
    if guest is None:
        raise PermissionError("This guest session is no longer available.")
    if session.scalar(select(BackgroundJob.id).where(
        BackgroundJob.workspace_id == guest.id, BackgroundJob.status.in_(ACTIVE_JOB_STATUSES)
    ).limit(1)):
        raise DemoBusy("Wait for the active job to finish or cancel it before resetting the demo.")
    _clear(session, guest.id)
    return _seed(session, guest)


def cleanup_expired_guests(session: Session, *, limit: int = 25) -> int:
    """Worker maintenance. Leave live, busy, and historical shared users alone."""
    if current_actor().workspace_id is not None:
        raise PermissionError("Guest cleanup runs outside user sessions.")
    now = datetime.now(timezone.utc)
    live = select(UserSession.id).where(
        UserSession.user_id == User.id, UserSession.expires_at > now, UserSession.revoked_at.is_(None)
    ).exists()
    # Never remove the creator of an archived job or interrupt active work.
    busy = select(BackgroundJob.id).where(
        ((BackgroundJob.workspace_id == User.id) & BackgroundJob.status.in_(ACTIVE_JOB_STATUSES))
        | ((BackgroundJob.created_by_user_id == User.id) & (BackgroundJob.workspace_id != User.id))
    ).exists()
    stale = session.scalars(select(User.id).where(
        User.role == ROLE_GUEST, User.created_via == CREATED_VIA_GUEST, User.id != ARCHIVE, ~live, ~busy,
    ).order_by(User.created_at, User.id).limit(limit).with_for_update(skip_locked=True)).all()
    for owner in stale:
        _clear(session, owner)
        session.execute(delete(UserSession).where(UserSession.user_id == owner))
        session.execute(delete(User).where(User.id == owner, User.role == ROLE_GUEST))
    return len(stale)
