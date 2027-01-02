"""Shared contact policy for CSV uploads and the single-lead editor."""
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.actor import current_actor
from app.core.contact_identity import BLOCKED, contact_key, normalize_email, normalize_status
from app.core.workspace import ARCHIVE
from app.models.auth import User
from app.models.lead import ContactSuppression, Lead

__all__ = ["contact_key", "normalize_email", "normalize_status", "suppression_map",
           "apply_preference", "invalidate_rankings", "key_for", "lock_contacts"]


def lock_contacts(session: Session) -> None:
    """Serialize contact edits and imports within one workspace, including new identities."""
    owner = current_actor().workspace_id
    if owner is not None:
        if session.get_bind().dialect.name == "sqlite":
            # SQLite ignores FOR UPDATE. Reserve the writer before duplicate checks.
            session.execute(update(User).where(User.id == owner).values(username=User.username)
                            .execution_options(synchronize_session=False))
        else:
            session.execute(select(User.id).where(User.id == owner).with_for_update()).scalar_one()


def key_for(lead: Lead) -> str:
    return contact_key(company_name=lead.company_name, website=lead.website,
                       contact_email=lead.contact_email, contact_name=lead.contact_name)


def suppression_map(session: Session, keys: list[str]) -> dict[str, str]:
    if not keys:
        return {}
    owner = current_actor().workspace_id or ARCHIVE
    stmt = select(ContactSuppression.contact_key, ContactSuppression.status).where(
        ContactSuppression.workspace_id == owner, ContactSuppression.contact_key.in_(keys))
    return dict(session.execute(stmt).all())


def apply_preference(session: Session, lead: Lead, status: str | None = None) -> str:
    """A later edit or import cannot override a hold. Cover both sides of an identity change."""
    owner = current_actor().workspace_id or ARCHIVE
    if lead.workspace_id is not None and lead.workspace_id != owner:
        raise ValueError("The contact belongs to another workspace.")
    new_key = key_for(lead)
    keys = list(dict.fromkeys((lead.contact_key or new_key, new_key)))
    known = suppression_map(session, keys)
    previous = lead.status if lead.status in BLOCKED else None
    incoming = normalize_status(status)
    hold = previous or next(iter(known.values()), None) or (incoming if incoming in BLOCKED else None)
    lead.contact_key = new_key
    if hold:
        insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
        for key in keys:
            if key not in known:
                session.execute(insert(ContactSuppression.__table__).values(
                    workspace_id=owner, contact_key=key, status=hold,
                ).on_conflict_do_nothing(index_elements=["workspace_id", "contact_key"]))
        session.execute(update(Lead).where(
            Lead.workspace_id == owner, Lead.contact_key.in_(keys), Lead.status.not_in(BLOCKED)
        ).values(status=hold))
        lead.status = hold
    elif not lead.status:
        lead.status = "new"
    return lead.status


def invalidate_rankings(session: Session, lead: Lead) -> None:
    """Keep the previous scores as history and require a fresh match after an edit."""
    lead.ranking_changed_at = datetime.now(timezone.utc)
