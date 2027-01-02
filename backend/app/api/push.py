from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_session
from app.models import IntegrationPush, Lead, LeadBatch, WorkflowEvent
from app.models.lead_batch import INCOMPLETE_BATCH_STATUSES
from app.schemas.integration_push import (
    BatchPushResult,
    BatchPushSummary,
    DeliveryResolution,
    IntegrationPushRead,
    PushRequest,
    PushPreview,
)
from app.schemas.pagination import Page
from app.services.integration_push import (
    SLACK,
    BlockedLeadError,
    DeliveryInProgressError,
    DeliveryNotApprovedError,
    DeliveryOutcomeUnknownError,
    IncompleteImportError,
    ResolutionError,
    current_hot_lead_ids,
    current_ranking,
    deliver_lead_to_slack,
    preview_slack,
    PreviewError,
    resolve_unknown_delivery,
)
from app.core.actor import actor_label
from app.services.pagination import pagination_params, paginate

router = APIRouter(tags=["push"])


def _validate_integration_type(integration_type: str) -> None:
    if (integration_type or "").strip().lower() != SLACK:
        raise HTTPException(
            status_code=400,
            detail="Unsupported integration_type. Only 'slack' is supported in Phase 6.",
        )


def _require_complete_batch(lead: Lead) -> None:
    """Part C.4 of the Phase 3 closeout: a batch whose CSV upload only
    partially committed (some chunks failed/were never reached, e.g. the
    row-count limit was hit mid-stream) must be excluded from dispatch
    through every push entry point -- not overridable by force=true, same
    precedence as the blocked-lead-status check. A lead's own batch may be
    None only in tests that construct a Lead without one; treated as
    complete (nothing to exclude) in that case.
    """
    batch = lead.batch
    if batch is not None and batch.status in INCOMPLETE_BATCH_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Batch {batch.id} is only partially imported (status='{batch.status}') "
                "and is excluded from Slack routing until the import completes. "
                "This cannot be overridden with force=true."
            ),
        )


@router.get("/api/leads/{lead_id}/push-preview", response_model=PushPreview)
def get_push_preview(lead_id: UUID, session: Session = Depends(get_session)) -> dict:
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    _require_complete_batch(lead)
    try:
        return preview_slack(session, lead)
    except (DeliveryInProgressError, DeliveryOutcomeUnknownError) as error:
        raise HTTPException(status_code=409, detail={
            "message": str(error), "push_id": str(error.push.id), "status": error.push.status,
        }) from None
    except (BlockedLeadError, IncompleteImportError, DeliveryNotApprovedError, PreviewError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from None


@router.post(
    "/api/leads/{lead_id}/push",
    response_model=IntegrationPushRead,
    status_code=status.HTTP_200_OK,
)
def push_one_lead(
    lead_id: UUID,
    request: PushRequest,
    session: Session = Depends(get_session),
) -> IntegrationPush:
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")

    _validate_integration_type(request.integration_type)
    _require_complete_batch(lead)

    # Ranking is against the active seller profile's target customers. A
    # lead ranked only against earlier preferences has no current ranking.
    ranking = current_ranking(session, lead)
    if ranking is None:
        raise HTTPException(
            status_code=400,
            detail="Lead needs a current ranking against the active seller profile before it can be pushed.",
        )

    if ranking.band != "strong_match" and not request.force:
        raise HTTPException(
            status_code=400,
            detail="Only Hot leads can be pushed unless force=true.",
        )

    try:
        result = deliver_lead_to_slack(session, lead, redeliver=request.redeliver, actor="api:lead-push",
                                       ranking=ranking, preview_hash=request.preview_hash)
    except PreviewError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    except (DeliveryInProgressError, DeliveryOutcomeUnknownError) as e:
        session.commit()
        raise HTTPException(status_code=409, detail={
            "message": str(e), "push_id": str(e.push.id) if e.push is not None else None,
            "status": e.push.status if e.push is not None else None,
        }) from e
    except BlockedLeadError as e:
        # Persist the audit WorkflowEvent the service already added, then
        # report the block. This is not overridable by force=true.
        session.commit()
        raise HTTPException(
            status_code=400,
            detail=(
                f"Lead status is '{e.lead_status}' and blocks outreach "
                "delivery. This cannot be overridden with force=true."
            ),
        ) from e
    except IncompleteImportError as e:
        session.commit()
        raise HTTPException(
            status_code=400,
            detail=(
                f"The lead's batch is only partially imported (status='{e.batch_status}'). "
                "This cannot be overridden with force=true."
            ),
        ) from e
    except DeliveryNotApprovedError as e:
        session.commit()
        raise HTTPException(
            status_code=409,
            detail=(
                "Not delivered: the current outreach draft has no approval that "
                "applies to its exact content and current inputs ("
                + ", ".join(e.blockers)
                + "). Review the current draft first. This cannot be overridden "
                "with force=true."
            ),
        ) from e
    session.commit()
    item = IntegrationPushRead.model_validate(result.push)
    item.replay = result.replay
    return item


@router.post("/api/pushes/{push_id}/resolve", response_model=IntegrationPushRead)
def resolve_push(push_id: UUID, body: DeliveryResolution, session: Session = Depends(get_session)) -> IntegrationPushRead:
    """Phase 11: record what an operator found in Slack for a delivery whose
    outcome is unknown. Nothing is sent by this endpoint."""
    push = session.get(IntegrationPush, push_id)
    if push is None:
        raise HTTPException(status_code=404, detail="Push not found")
    try:
        push = resolve_unknown_delivery(session, push, body.resolution, body.note, actor_label())
    except ResolutionError as e:
        session.rollback()
        raise HTTPException(status_code=e.status_code, detail=e.detail) from None
    return IntegrationPushRead.model_validate(push)


@router.post(
    "/api/batches/{batch_id}/push-hot",
    response_model=BatchPushSummary,
    status_code=status.HTTP_200_OK,
)
def push_batch_hot_leads(
    batch_id: UUID,
    request: PushRequest,
    session: Session = Depends(get_session),
) -> BatchPushSummary:
    batch = session.get(LeadBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")

    _validate_integration_type(request.integration_type)
    if batch.status in INCOMPLETE_BATCH_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Batch {batch.id} is only partially imported (status='{batch.status}') "
                "and is excluded from Slack routing until the import completes. "
                "This cannot be overridden with force=true."
            ),
        )

    hot_ids = current_hot_lead_ids(session, batch_id)
    hot_leads = list(
        session.execute(select(Lead).where(Lead.id.in_(hot_ids)).order_by(Lead.id)).scalars()
    ) if hot_ids else []

    pushed = skipped = failed = blocked = uncertain = 0
    results: list[BatchPushResult] = []

    for lead in hot_leads:
        try:
            result = deliver_lead_to_slack(session, lead, redeliver=request.force, actor="api:batch-push")
            push = result.push
        except PreviewError as error:
            blocked += 1
            results.append(BatchPushResult(lead_id=lead.id, company_name=lead.company_name,
                                           status="blocked", reason=str(error)))
            continue
        except (DeliveryInProgressError, DeliveryOutcomeUnknownError) as e:
            uncertain += 1
            results.append(
                BatchPushResult(
                    lead_id=lead.id,
                    company_name=lead.company_name,
                    status="outcome_unknown" if isinstance(e, DeliveryOutcomeUnknownError) else "in_progress",
                    push_id=e.push.id if e.push is not None else None,
                    reason=str(e)[:200],
                )
            )
            continue
        except BlockedLeadError as e:
            # Not overridable by force=true: distinct from "skipped" (already
            # pushed) and from "failed" (attempted delivery, transport error).
            # No IntegrationPush row exists for this lead/attempt.
            blocked += 1
            results.append(
                BatchPushResult(
                    lead_id=lead.id,
                    company_name=lead.company_name,
                    status="blocked",
                    reason=(
                        f"lead status is '{e.lead_status}'; blocked from "
                        "outreach delivery, not overridable by force=true"
                    ),
                )
            )
            continue
        except (IncompleteImportError, DeliveryNotApprovedError) as e:
            blocked += 1
            reason = (
                "no current approval of the exact draft ("
                + ", ".join(e.blockers) + "); not overridable by force=true"
                if isinstance(e, DeliveryNotApprovedError)
                else f"batch only partially imported (status='{e.batch_status}')"
            )
            results.append(
                BatchPushResult(
                    lead_id=lead.id,
                    company_name=lead.company_name,
                    status="blocked",
                    reason=reason,
                )
            )
            continue
        if result.replay:
            skipped += 1
            results.append(
                BatchPushResult(
                    lead_id=lead.id,
                    company_name=lead.company_name,
                    status="skipped",
                    push_id=push.id,
                    reason="this approved draft was already pushed",
                )
            )
            continue
        if push.status == "unknown":
            uncertain += 1
            results.append(
                BatchPushResult(
                    lead_id=lead.id, company_name=lead.company_name, status="outcome_unknown",
                    push_id=push.id, reason=(push.response_text or "")[:200] or None,
                )
            )
            continue

        if push.status in ("success", "mock_success"):
            pushed += 1
            results.append(
                BatchPushResult(
                    lead_id=lead.id,
                    company_name=lead.company_name,
                    status=push.status,
                    push_id=push.id,
                )
            )
        else:
            failed += 1
            results.append(
                BatchPushResult(
                    lead_id=lead.id,
                    company_name=lead.company_name,
                    status="failed",
                    push_id=push.id,
                    reason=(push.response_text or "")[:200] or None,
                )
            )

    session.add(
        WorkflowEvent(
            batch_id=batch.id,
            event_type="batch_hot_leads_pushed",
            event_data={
                "integration_type": SLACK,
                "hot_leads_found": len(hot_leads),
                "pushed": pushed,
                "skipped": skipped,
                "failed": failed,
                "blocked": blocked,
                "uncertain": uncertain,
            },
        )
    )
    session.commit()

    return BatchPushSummary(
        batch_id=batch_id,
        hot_leads_found=len(hot_leads),
        pushed=pushed,
        skipped=skipped,
        failed=failed,
        blocked=blocked,
        uncertain=uncertain,
        results=results,
    )


@router.get(
    "/api/leads/{lead_id}/pushes",
    response_model=Page[IntegrationPushRead],
)
def list_lead_pushes(
    lead_id: UUID,
    pagination: tuple[int, int] = Depends(pagination_params),
    session: Session = Depends(get_session),
) -> Page[IntegrationPushRead]:
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    limit, offset = pagination
    stmt = (
        select(IntegrationPush)
        .where(IntegrationPush.lead_id == lead_id)
        .order_by(IntegrationPush.created_at.desc(), IntegrationPush.id.desc())
    )
    return paginate(session, stmt, limit=limit, offset=offset, schema=IntegrationPushRead)
