"""Explicit operator-reported outcomes and in-app reminders. No messages are sent."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_session
from app.models import Lead, WorkflowEvent
from app.models.lead import DISQUALIFIED_STATUSES
from app.schemas.pagination import Page
from app.services.pagination import pagination_params

router = APIRouter(prefix="/api", tags=["lead activity"])

Action = Literal["contacted", "replied", "converted", "set_reminder", "clear_reminder"]
EVENTS = {"contacted": "lead_contacted", "replied": "lead_replied", "converted": "lead_converted",
          "set_reminder": "lead_reminder_set", "clear_reminder": "lead_reminder_cleared"}
ACTIONS = {value: key for key, value in EVENTS.items()}
REMINDERS = (EVENTS["set_reminder"], EVENTS["clear_reminder"])


class ActivityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Action
    due_at: AwareDatetime | None = None


class Entry(BaseModel):
    action: Action
    created_at: datetime
    due_at: datetime | None = None


class Activity(BaseModel):
    lead_id: UUID
    blocked: bool
    contacted_at: datetime | None
    replied_at: datetime | None
    converted_at: datetime | None
    reminder_at: datetime | None
    history: list[Entry]


class Reminder(BaseModel):
    lead_id: UUID
    company_name: str
    contact_name: str | None
    due_at: datetime


def _utc(value: datetime) -> datetime:
    # SQLite returns naive values for stored UTC timestamps.
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _lead(session: Session, lead_id: UUID, *, lock: bool = False) -> Lead:
    stmt = select(Lead).where(Lead.id == lead_id)
    lead = session.scalar(stmt.with_for_update() if lock else stmt)
    if not lead:
        raise HTTPException(404, "Lead not found.")
    return lead


def _activity(session: Session, lead: Lead) -> Activity:
    event = WorkflowEvent
    latest = session.execute(select(event.event_type, func.max(event.created_at))
                             .where(event.lead_id == lead.id, event.event_type.in_(EVENTS.values()))
                             .group_by(event.event_type))
    timestamps = {key: _utc(value) for key, value in latest}
    recent = session.scalars(select(event).where(event.lead_id == lead.id, event.event_type.in_(EVENTS.values()))
                             .order_by(event.created_at.desc(), event.id.desc()).limit(20))
    history = [Entry(action=ACTIONS[row.event_type], created_at=_utc(row.created_at),
                     due_at=(row.event_data or {}).get("due_at")) for row in recent]
    # Outcomes are recorded once, so the latest reminder is always in this window.
    reminder = next((entry.due_at for entry in history if EVENTS[entry.action] in REMINDERS), None)
    return Activity(lead_id=lead.id, blocked=lead.status in DISQUALIFIED_STATUSES, history=history,
                    contacted_at=timestamps.get(EVENTS["contacted"]), replied_at=timestamps.get(EVENTS["replied"]),
                    converted_at=timestamps.get(EVENTS["converted"]), reminder_at=reminder)


@router.get("/leads/{lead_id}/activity")
def activity(lead_id: UUID, session: Session = Depends(get_session)) -> Activity:
    return _activity(session, _lead(session, lead_id))


@router.post("/leads/{lead_id}/activity")
def record(lead_id: UUID, body: ActivityInput, session: Session = Depends(get_session)) -> Activity:
    lead = _lead(session, lead_id, lock=True)
    current = _activity(session, lead)
    now = datetime.now(timezone.utc)
    data = {"occurred_at": now.isoformat(timespec="microseconds")}
    if body.action == "set_reminder":
        if current.blocked:
            raise HTTPException(409, "This lead is on a contact hold. Follow-up reminders are unavailable.")
        if not body.due_at or body.due_at <= now:
            raise HTTPException(422, "Choose a reminder time in the future.")
        if body.due_at == current.reminder_at:
            return current
        data["due_at"] = _utc(body.due_at).isoformat(timespec="microseconds")
    elif body.due_at is not None:
        raise HTTPException(422, "Only reminders accept a due time.")
    elif body.action == "clear_reminder":
        if not current.reminder_at:
            return current
    elif getattr(current, body.action + "_at") is not None:
        return current
    elif body.action == "contacted" and current.blocked:
        raise HTTPException(409, "This lead is on a contact hold.")
    session.add(WorkflowEvent(lead_id=lead.id, batch_id=lead.batch_id, created_at=now,
                              event_type=EVENTS[body.action], event_data=data))
    session.flush()
    result = _activity(session, lead)
    session.commit()
    return result


@router.get("/reminders/due")
def reminders(until: AwareDatetime | None = None, pagination: tuple[int, int] = Depends(pagination_params),
              session: Session = Depends(get_session)) -> Page[Reminder]:
    # Compare normalized UTC ISO dates only after selecting the latest reminder
    # event, so rescheduling to a later day never revives a previous due time.
    cutoff = _utc(until or datetime.now(timezone.utc)).isoformat(timespec="microseconds")
    event = WorkflowEvent
    latest = select(event.lead_id, event.event_data["due_at"].as_string().label("due_at"),
                    func.row_number().over(partition_by=event.lead_id,
                                           order_by=(event.created_at.desc(), event.id.desc())).label("n")
                    ).where(event.event_type.in_(REMINDERS)).subquery()
    stmt = (select(Lead.id.label("lead_id"), Lead.company_name, Lead.contact_name, latest.c.due_at)
            .join(latest, Lead.id == latest.c.lead_id)
            .where(latest.c.n == 1, latest.c.due_at <= cutoff, Lead.status.not_in(DISQUALIFIED_STATUSES)))
    limit, offset = pagination
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.execute(stmt.order_by(latest.c.due_at, Lead.id).offset(offset).limit(limit)).mappings()
    items = [Reminder.model_validate(row) for row in rows]
    return Page(items=items, total=total, limit=limit, offset=offset, has_more=offset + len(items) < total)
