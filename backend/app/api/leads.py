from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_session
from app.models import Lead, LeadBatch, WorkflowEvent
from app.models.lead import DISQUALIFIED_STATUSES
from app.schemas.lead import LeadEdit, LeadRead, ManualLead
from app.schemas.pagination import Page
from app.scoring import fit as fit_module
from app.services.fit_queries import current_ranking_profile, latest_fit_subquery
from app.services.fit_scoring import score_leads
from app.services.contacts import (
    apply_preference, contact_key, invalidate_rankings, lock_contacts, normalize_status,
)
from app.services.pagination import pagination_params, paginate

router = APIRouter(prefix="/api/leads", tags=["leads"])

SORT_FIT_DESC = "fit_score_desc"
SORT_FIT_ASC = "fit_score_asc"
SORT_CREATED_DESC = "created_at_desc"
VALID_SORTS = (SORT_CREATED_DESC, SORT_FIT_DESC, SORT_FIT_ASC)
VALID_BANDS = fit_module.BANDS


def _find_for_edit(session: Session, lead_id: UUID, *, archived: bool = False) -> Lead:
    lock_contacts(session)
    lead = session.scalar(select(Lead).where(Lead.id == lead_id)
                          .execution_options(include_archived=archived).with_for_update())
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    return lead


def _record(session: Session, lead: Lead, event: str, **data) -> None:
    session.add(WorkflowEvent(
        lead_id=lead.id, batch_id=lead.batch_id, event_type=event, event_data=data,
    ))


def _save(session: Session, payload: LeadEdit, lead: Lead | None = None) -> LeadRead:
    creating = lead is None
    if creating:
        lock_contacts(session)
        lead = Lead(status="new")
    fields = payload.model_dump(exclude_unset=True)
    preference = fields.pop("status", None)
    identity = contact_key(**{
        name: fields.get(name, getattr(lead, name))
        for name in ("company_name", "contact_email", "contact_name", "website")
    })
    if identity != lead.contact_key:
        duplicate = session.scalar(select(Lead).where(Lead.contact_key == identity).limit(1))
        if duplicate is not None:
            # An opt-out must still take effect when an existing contact was
            # entered a second time. Never overwrite the existing details.
            if creating and normalize_status(preference) in DISQUALIFIED_STATUSES:
                apply_preference(session, duplicate, preference)
                _record(session, duplicate, "contact_suppressed")
                session.commit()
                raise HTTPException(409, "This lead already exists. Its contact hold has been saved.")
            raise HTTPException(409, "This lead already exists. Edit the existing lead instead.")

    if creating:
        batch = session.scalar(select(LeadBatch).where(LeadBatch.source == "manual").limit(1))
        if batch is None:
            batch = LeadBatch(name="Manually added leads", source="manual", total_leads=0, processed_leads=0)
        batch.total_leads += 1
        batch.processed_leads += 1
        lead.batch = batch
        session.add(lead)

    extras = dict(lead.cleaned_data or {})
    changed = []
    for field, value in fields.items():
        value = value or None
        if field in {"notes", "pain_points"}:
            if extras.get(field) == value:
                continue
            if value is None:
                extras.pop(field, None)
            else:
                extras[field] = value
        elif getattr(lead, field) != value:
            setattr(lead, field, value)
        else:
            continue
        changed.append(field)
    lead.cleaned_data = extras or None
    old_status = lead.status
    apply_preference(session, lead, preference if preference != old_status else None)
    if lead.status != old_status:
        changed.append("status")
    if changed and not creating:
        invalidate_rankings(session, lead)
    session.flush()
    if creating or changed:
        _record(session, lead, "lead_created" if creating else "lead_updated", fields=changed)
        profile = current_ranking_profile(session)
        if profile is not None and profile.is_configured:
            _, _, error = score_leads(session, [lead], persist=True, profile=profile)[0]
            if error:
                raise HTTPException(500, "Unable to rank this lead. Please try saving again.") from error
    result = LeadRead.model_validate(lead)
    session.commit()
    return result


@router.post("", response_model=LeadRead, status_code=201)
def create_lead(payload: ManualLead, session: Session = Depends(get_session)) -> LeadRead:
    return _save(session, payload)


@router.patch("/{lead_id}", response_model=LeadRead)
def edit_lead(lead_id: UUID, payload: LeadEdit, session: Session = Depends(get_session)) -> LeadRead:
    return _save(session, payload, _find_for_edit(session, lead_id))


@router.post("/{lead_id}/archive", response_model=LeadRead)
def archive_lead(lead_id: UUID, session: Session = Depends(get_session)) -> LeadRead:
    lead = _find_for_edit(session, lead_id)
    apply_preference(session, lead)
    lead.archived_at = datetime.now(timezone.utc)
    _record(session, lead, "lead_archived")
    session.flush()
    result = LeadRead.model_validate(lead)
    session.commit()
    return result


@router.delete("/{lead_id}", status_code=204)
def delete_lead(lead_id: UUID, confirm: bool = False, session: Session = Depends(get_session)) -> Response:
    if not confirm:
        raise HTTPException(400, "Confirm deletion with confirm=true.")
    lead = _find_for_edit(session, lead_id, archived=True)
    apply_preference(session, lead)
    # Keep the identifier for prior audit events and the contact digest for
    # opt-outs. Remove editable details, including imported raw fields.
    lead.deleted_at = datetime.now(timezone.utc)
    lead.company_name = "Deleted contact"
    for field in ("website", "industry", "contact_name", "contact_email", "contact_title",
                  "company_size", "location", "source", "cleaned_data", "source_raw_data"):
        setattr(lead, field, None)
    _record(session, lead, "lead_deleted")
    session.commit()
    return Response(status_code=204)


@router.get("", response_model=Page[LeadRead])
def list_leads(
    batch_id: UUID | None = None,
    fit_band: str | None = Query(
        None,
        description=(
            "Filter to leads whose current ranking (against the active seller "
            "profile's target customers) has this band "
            "(strong_match/partial_match/weak_match/insufficient_evidence). "
            "Excludes leads without a current ranking."
        ),
    ),
    min_fit_score: int | None = Query(
        None, ge=0, le=100,
        description="Filter to leads whose current ranking score is >= this value. Excludes leads without a current ranking.",
    ),
    sort: str = Query(SORT_CREATED_DESC, description=f"One of {VALID_SORTS}"),
    pagination: tuple[int, int] = Depends(pagination_params),
    session: Session = Depends(get_session),
) -> Page[LeadRead]:
    if sort not in VALID_SORTS:
        raise HTTPException(status_code=400, detail=f"sort must be one of {VALID_SORTS}")
    if fit_band is not None and fit_band not in VALID_BANDS:
        raise HTTPException(status_code=400, detail=f"fit_band must be one of {VALID_BANDS}")

    limit, offset = pagination
    needs_fit_join = fit_band is not None or min_fit_score is not None or sort in (
        SORT_FIT_DESC, SORT_FIT_ASC,
    )
    filtering_by_fit = fit_band is not None or min_fit_score is not None

    if needs_fit_join:
        # Latest current ranking per lead -- the same definition every
        # reader uses (app/services/fit_queries.py).
        latest_fit = latest_fit_subquery(current_ranking_profile(session))
        join_on = Lead.id == latest_fit.c.lead_id
        # Filtering by fit requires an INNER join (an unscored lead has no
        # fit_score/band to compare against, so it's correctly excluded).
        # Sorting alone must still show unscored leads (Part E: "support
        # unscored leads") -- an OUTER join keeps them, ordered last in
        # both directions (see the order_by below).
        stmt = (
            select(Lead).join(latest_fit, join_on)
            if filtering_by_fit
            else select(Lead).outerjoin(latest_fit, join_on)
        )
        if batch_id is not None:
            stmt = stmt.where(Lead.batch_id == batch_id)
        if fit_band is not None:
            stmt = stmt.where(latest_fit.c.band == fit_band)
        if min_fit_score is not None:
            stmt = stmt.where(latest_fit.c.fit_score >= min_fit_score)

        # Unscored leads (NULL score) sort LAST in both directions, spelled
        # out as an explicit "is null" key rather than relying on NULLS
        # LAST support/defaults, which differ between Postgres (NULLs
        # sort as largest) and SQLite (as smallest). Ties within a score
        # use the list's usual created_at/id order, so pages are stable.
        unscored_last = latest_fit.c.fit_score.is_(None).asc()
        if sort == SORT_FIT_DESC:
            stmt = stmt.order_by(
                unscored_last, latest_fit.c.fit_score.desc(),
                Lead.created_at.desc(), Lead.id.desc(),
            )
        elif sort == SORT_FIT_ASC:
            stmt = stmt.order_by(
                unscored_last, latest_fit.c.fit_score.asc(),
                Lead.created_at.desc(), Lead.id.desc(),
            )
        else:
            stmt = stmt.order_by(Lead.created_at.desc(), Lead.id.desc())
    else:
        stmt = select(Lead).order_by(Lead.created_at.desc(), Lead.id.desc())
        if batch_id is not None:
            stmt = stmt.where(Lead.batch_id == batch_id)

    return paginate(session, stmt, limit=limit, offset=offset, schema=LeadRead)


@router.get("/{lead_id}", response_model=LeadRead)
def get_lead(lead_id: UUID, session: Session = Depends(get_session)) -> Lead:
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    return lead
