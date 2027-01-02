"""The rep's workspace: the lead inbox and which model drafts right now."""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.ai.status import ai_status
from app.core.database import get_session
from app.services.inbox import query_inbox
from app.services.pagination import pagination_params

router = APIRouter(prefix="/api", tags=["workspace"])

Stage = Literal["needs_score", "needs_draft", "to_review", "outdated", "rejected", "approved", "simulated", "sent"]


class InboxItem(BaseModel):
    id: UUID
    company_name: str
    contact_name: str | None
    contact_title: str | None
    industry: str | None
    batch_id: UUID
    batch_name: str | None
    batch_created_at: datetime
    # Current ranking against the active seller profile's target customers.
    # priority None with a band = "needs data"; no band = not ranked (yet,
    # or only against earlier target preferences: ranking_outdated).
    priority: Literal["Hot", "Warm", "Cold"] | None
    score: int | None
    band: str | None
    evidence_coverage_pct: float | None
    ranking_reason: str | None
    strongest_match: str | None
    missing_fields: list[str]
    ranking_outdated: bool
    stage: Stage
    delivery_unknown: bool
    delivery_mode: Literal["mock", "real"] | None
    draft_model: str | None
    blocked: bool
    updated_at: datetime


class RankingState(BaseModel):
    state: Literal["ready", "no_active_profile", "setup_required"]
    profile_version: str | None
    profile_kind: str | None


class InboxPage(BaseModel):
    items: list[InboxItem]
    total: int
    limit: int
    offset: int
    counts: dict[str, int]
    ranking: RankingState


class AIStatus(BaseModel):
    model: str
    fallback_active: bool
    mode: Literal["mock", "fine_tuned", "openai", "unavailable"]
    label: str
    detail: str
    fine_tuned_selected: bool
    fine_tuned_connected: bool
    fallback_enabled: bool
    base_model: str
    adapter: str


@router.get("/inbox", response_model=InboxPage)
def get_inbox(
    stage: Stage | None = None,
    priority: Literal["Hot", "Warm", "Cold", "needs_data"] | None = None,
    q: str | None = Query(None, max_length=100),
    actionable: bool = False,
    batch_id: UUID | None = None,
    pagination: tuple[int, int] = Depends(pagination_params),
    session: Session = Depends(get_session),
) -> dict:
    """Every lead with its current ranking and workflow stage, Hot first.
    Stages: needs_score, needs_draft, to_review, outdated, rejected,
    approved, simulated, sent. `ranking.state` says whether leads can be ranked."""
    limit, offset = pagination
    return query_inbox(session, stage=stage, priority=priority, q=q, limit=limit, offset=offset,
                       actionable=actionable, batch_id=batch_id)


@router.get("/ai/status", response_model=AIStatus)
async def get_ai_status() -> dict:
    """Which model writes drafts right now, and whether the fine-tuned
    model's server is reachable (checked with a short, cached probe)."""
    return await run_in_threadpool(ai_status)
