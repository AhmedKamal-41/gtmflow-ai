"""Database-backed inbox for all visible leads in the current workspace.

Review applicability depends on rebuilding the grounded AI input and content
hashes in Python. Only leads with operational drafts need that check. We
stream those in bounded groups, then use their exact review decisions in SQL
alongside the live score, delivery and contact states. All filtering,
counting, sorting and pagination happens in the database.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import Uuid, and_, any_, case, func, literal, or_, select, true
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from app.models import AIOutput, IntegrationPush, Lead, LeadBatch, LeadFitScore, WorkflowEvent
from app.models.integration_push import PUSH_MOCK_SUCCESS, PUSH_PENDING, PUSH_SUCCESS, PUSH_UNKNOWN
from app.models.lead import DISQUALIFIED_STATUSES
from app.models.lead_batch import INCOMPLETE_BATCH_STATUSES
from app.scoring import fit
from app.services import fit_queries
from app.services.draft_review import (
    STATUS_PENDING, STATUS_REJECTED, operational_outreach_clause, review_states,
)

STAGES = ("needs_score", "needs_draft", "to_review", "outdated", "rejected", "approved", "simulated", "sent")
ACTIONABLE_STAGES = ("needs_score", "needs_draft", "to_review", "outdated", "approved")
STALE_DRAFT_BLOCKERS = frozenset({fit.GAP_DRAFT_INPUTS_CHANGED, fit.GAP_DRAFT_NOT_FROM_ACTIVE_PROFILE,
                                  fit.GAP_APPROVAL_WITHOUT_CONTENT_IDENTITY})
PRIORITY_ORDER = {"Hot": 0, "Warm": 1, "Cold": 2, None: 3}
_REVIEW_PAGE = 400


def ranking_sort_key(priority: str | None, score: int | None, has_ranking: bool) -> tuple[int, int]:
    """Hot, Warm, Cold, then needs data, then unranked. Higher score first."""
    tier = PRIORITY_ORDER[priority] if priority else (3 if has_ranking else 4)
    return tier, -(score if score is not None else -1)


def ranking_fields(row: LeadFitScore | None) -> dict:
    return {
        "priority": fit.priority_for_band(row.band) if row else None,
        "score": row.fit_score if row else None,
        "band": row.band if row else None,
        "evidence_coverage_pct": row.evidence_coverage_pct if row else None,
        "ranking_reason": fit.explain(row.criteria, row.band) if row else None,
        **fit.ranking_explanation(row.criteria if row else [], row.band if row else None),
    }


@dataclass
class _DraftIndex:
    stages: dict[str, list[UUID]] = field(default_factory=lambda: defaultdict(list))
    models: dict[UUID, str | None] = field(default_factory=dict)
    deliveries: dict[UUID, str] = field(default_factory=dict)


def _draft_index(session: Session) -> _DraftIndex:
    index = _DraftIndex()
    with_draft = select(AIOutput.lead_id).where(operational_outreach_clause())
    stmt = (select(Lead).where(Lead.id.in_(with_draft)).order_by(Lead.id)
            .execution_options(yield_per=_REVIEW_PAGE))
    for leads in session.scalars(stmt).partitions():
        states = review_states(session, leads)
        approved = [s.draft.id for s in states.values() if s.draft and s.approval_applicable]
        if approved:
            pushes = select(
                IntegrationPush.lead_id, IntegrationPush.approved_output_id,
                IntegrationPush.approved_content_hash, IntegrationPush.status,
            ).where(
                IntegrationPush.approved_output_id.in_(approved),
                IntegrationPush.status.in_((PUSH_SUCCESS, PUSH_MOCK_SUCCESS)),
            )
            for lead_id, output_id, digest, status in session.execute(pushes):
                state = states.get(lead_id)
                if (state and state.draft and state.draft.id == output_id
                        and state.draft_content_hash == digest):
                    # A real delivery takes precedence over an earlier simulation.
                    if status == PUSH_SUCCESS:
                        index.deliveries[lead_id] = "real"
                    else:
                        index.deliveries.setdefault(lead_id, "mock")
        for lead_id, state in states.items():
            if not state.draft:
                continue
            index.models[lead_id] = state.draft.model_used
            if state.status == STATUS_REJECTED:
                stage = "rejected"
            elif STALE_DRAFT_BLOCKERS.intersection(state.delivery_blockers):
                stage = "outdated"
            elif state.status == STATUS_PENDING:
                stage = "to_review"
            elif state.approval_applicable:
                stage = {"real": "sent", "mock": "simulated"}.get(index.deliveries.get(lead_id), "approved")
            else:
                stage = "outdated"
            index.stages[stage].append(lead_id)
    return index


def current_draft_counts(session: Session) -> dict[str, int]:
    """Each active lead contributes at most one current operational draft."""
    stages = _draft_index(session).stages
    delivered = len(stages["sent"])
    simulated = len(stages["simulated"])
    return {
        "drafted": sum(map(len, stages.values())),
        "pending_review": len(stages["to_review"]),
        "approved": len(stages["approved"]) + delivered + simulated,
        "rejected": len(stages["rejected"]),
        "outdated": len(stages["outdated"]),
        "sent": delivered,
        "simulated": simulated,
    }


def _ids(session: Session, column, ids: list[UUID]):
    """Avoid parameter limits, even with tens of thousands of drafts."""
    if len(ids) <= 100:
        return column.in_(ids)
    if session.get_bind().dialect.name == "postgresql":
        return column == any_(literal(ids, type_=ARRAY(Uuid())))
    values = func.json_each(json.dumps([i.hex for i in ids])).table_valued("value")
    return column.in_(select(values.c.value))


def _inbox_rows(session: Session, profile, drafts: _DraftIndex):
    # Narrow window projections keep the large score criteria and delivery
    # payload JSON out of the ordering, counting and filtering passes.
    # Fresh imports can precede PostgreSQL autovacuum statistics. Explicit
    # materialization prevents a window scan from rerunning once per lead.
    scores = select(
        LeadFitScore.id, LeadFitScore.lead_id, LeadFitScore.band, LeadFitScore.fit_score,
        func.row_number().over(partition_by=LeadFitScore.lead_id,
                               order_by=fit_queries.LATEST_FIT_ORDER).label("rn"),
    ).where(fit_queries.current_version_clause(profile)).cte("scores").prefix_with("MATERIALIZED", dialect="postgresql")
    history = select(LeadFitScore.lead_id).distinct().cte("history").prefix_with("MATERIALIZED", dialect="postgresql")
    pushes = select(
        IntegrationPush.lead_id, IntegrationPush.status,
        func.row_number().over(partition_by=IntegrationPush.lead_id,
                               order_by=(IntegrationPush.created_at.desc(), IntegrationPush.id.desc())).label("rn"),
    ).cte("deliveries").prefix_with("MATERIALIZED", dialect="postgresql")
    stage = case(
        *((_ids(session, Lead.id, ids), name) for name, ids in drafts.stages.items()),
        (scores.c.id.is_not(None), "needs_draft"), else_="needs_score",
    )
    return (
        select(
            Lead.id, Lead.company_name, Lead.contact_name, Lead.contact_email, Lead.created_at, Lead.batch_id,
            Lead.contact_title, Lead.industry, Lead.updated_at,
            LeadBatch.name.label("batch_name"), LeadBatch.created_at.label("batch_created_at"),
            Lead.status.in_(DISQUALIFIED_STATUSES).label("blocked"),
            LeadBatch.status.in_(INCOMPLETE_BATCH_STATUSES).label("incomplete"),
            scores.c.id.label("score_id"), scores.c.band, scores.c.fit_score,
            and_(scores.c.id.is_(None), history.c.lead_id.is_not(None)).label("ranking_outdated"),
            stage.label("stage"),
            func.coalesce(pushes.c.status, "").label("push_status"),
        )
        .select_from(Lead).join(LeadBatch, LeadBatch.id == Lead.batch_id)
        .outerjoin(scores, and_(scores.c.lead_id == Lead.id, scores.c.rn == 1))
        .outerjoin(history, history.c.lead_id == Lead.id)
        .outerjoin(pushes, and_(pushes.c.lead_id == Lead.id, pushes.c.rn == 1))
        .cte("inbox")
    )


def _filters(rows, *, stage, priority, q, actionable, batch_id):
    c = rows.c
    conditions = [true()]
    if stage:
        conditions.append(c.stage == stage)
    if priority:
        band = fit.BAND_INSUFFICIENT_EVIDENCE if priority == "needs_data" else fit.BAND_BY_PRIORITY[priority]
        conditions.append(c.band == band)
    if batch_id is not None:
        conditions.append(c.batch_id == batch_id)
    needle = (q or "").strip().lower()
    if needle:
        conditions.append(or_(
            func.lower(c.company_name).contains(needle, autoescape=True),
            func.lower(c.contact_name).contains(needle, autoescape=True),
            func.lower(c.contact_email).contains(needle, autoescape=True),
        ))
    if actionable:
        contacted = select(WorkflowEvent.lead_id).where(
            WorkflowEvent.lead_id.is_not(None),
            WorkflowEvent.event_type.in_(("lead_contacted", "lead_replied", "lead_converted")),
        )
        conditions.extend((~c.blocked, ~c.incomplete, c.stage.in_(ACTIONABLE_STAGES),
                           c.push_status.not_in((PUSH_UNKNOWN, PUSH_PENDING)), c.id.not_in(contacted)))
    return and_(*conditions)


def _counts(session: Session, rows, filters) -> tuple[int, dict[str, int]]:
    c = rows.c
    tests = {name: c.stage == name for name in STAGES}
    tests.update(hot=c.band == fit.BAND_STRONG, needs_data=c.band == fit.BAND_INSUFFICIENT_EVIDENCE,
                 ranking_outdated=c.ranking_outdated, delivery_unknown=c.push_status == PUSH_UNKNOWN)
    statement = select(
        func.count().label("all"), func.count().filter(filters).label("total"),
        *(func.count().filter(condition).label(name) for name, condition in tests.items()),
    ).select_from(rows)
    counts = dict(session.execute(statement).mappings().one())
    return counts.pop("total"), counts


def _items(session: Session, rows, drafts: _DraftIndex, filters, limit: int | None, offset: int) -> list[dict]:
    c = rows.c
    tier = case({band: PRIORITY_ORDER[priority] for band, priority in fit.PRIORITY_BY_BAND.items()},
                value=c.band, else_=4)
    order = (tier, func.coalesce(c.fit_score, -1).desc(), func.lower(c.company_name),
             c.created_at.desc(), c.id.desc())
    page = session.execute(select(rows).where(filters).order_by(*order).limit(limit).offset(offset)).all()
    score_ids = [item.score_id for item in page if item.score_id is not None]
    scores = {}
    if score_ids:
        stmt = select(LeadFitScore).where(_ids(session, LeadFitScore.id, score_ids))
        scores = {score.id: score for score in session.scalars(stmt)}
    return [{
        "id": item.id,
        "company_name": item.company_name,
        "contact_name": item.contact_name,
        "contact_title": item.contact_title,
        "industry": item.industry,
        "batch_id": item.batch_id,
        "batch_name": item.batch_name,
        "batch_created_at": item.batch_created_at,
        **ranking_fields(scores.get(item.score_id)),
        "ranking_outdated": item.ranking_outdated,
        "stage": item.stage,
        "delivery_unknown": item.push_status == PUSH_UNKNOWN,
        "delivery_mode": drafts.deliveries.get(item.id),
        "draft_model": drafts.models.get(item.id),
        "blocked": item.blocked,
        "updated_at": item.updated_at,
    } for item in page]


def build_inbox(session: Session, profile=fit_queries.ACTIVE) -> list[dict]:
    """Compatibility for callers that explicitly request the full working set."""
    drafts = _draft_index(session)
    rows = _inbox_rows(session, fit_queries._resolve(session, profile), drafts)
    return _items(session, rows, drafts, true(), None, 0)


def query_inbox(session: Session, *, stage: str | None, priority: str | None, q: str | None,
                limit: int, offset: int, actionable: bool = False, batch_id: UUID | None = None) -> dict:
    profile = fit_queries.current_ranking_profile(session)
    drafts = _draft_index(session)
    rows = _inbox_rows(session, profile, drafts)
    filters = _filters(rows, stage=stage, priority=priority, q=q, actionable=actionable, batch_id=batch_id)
    total, counts = _counts(session, rows, filters)
    items = _items(session, rows, drafts, filters, limit, offset) if offset < total else []
    return {"items": items, "total": total, "limit": limit, "offset": offset, "counts": counts,
            "ranking": {"state": fit_queries.ranking_state(profile),
                        "profile_version": profile.version if profile else None,
                        "profile_kind": profile.profile_kind if profile else None}}
