from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.actor import current_actor
from app.core.config import settings
from app.core.database import get_session
from app.models.auth import ROLE_OPERATOR
from app.schemas.demo import DemoRunResponse
from app.services.demo import run_demo
from app.services.guest_demo import DemoBusy, DemoUnavailable, reset_guest

router = APIRouter(prefix="/api/demo", tags=["demo"])


@router.post("/run", response_model=DemoRunResponse, status_code=status.HTTP_201_CREATED)
def post_run_demo(request: Request, session: Session = Depends(get_session)) -> dict:
    """Local operator smoke test with mock providers only."""
    if (current_actor().role != ROLE_OPERATOR or not settings.use_mock_ai or settings.slack_webhook_url
            or not request.client or request.client.host not in {"127.0.0.1", "::1", "testclient"}):
        raise HTTPException(403, "This workflow test is available only to local operators in mock mode.")
    return run_demo(session)


@router.post("/reset")
def post_reset_demo(session: Session = Depends(get_session)) -> dict[str, int]:
    """Replace only the authenticated guest's samples, keeping the same session."""
    try:
        count = reset_guest(session)
        session.commit()
        return {"total_leads": count}
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except DemoBusy as exc:
        raise HTTPException(409, str(exc)) from None
    except DemoUnavailable:
        session.rollback()
        raise HTTPException(503, "The demo could not reset. Your previous sample data is unchanged.") from None
