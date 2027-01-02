from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.ai.client import AIConfigError
from app.ai.tool_calling import MOCK_ASSISTANT_MODEL
from app.core.config import settings
from app.core.database import get_session
from app.models.auth import ROLE_GUEST, ROLE_OPERATOR
from app.schemas.assistant import AssistantRequest, AssistantResult
from app.services.lead_assistant import AssistantError, run_assistant

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


@router.get("/status")
def assistant_status(request: Request) -> dict:
    role = request.state.auth.role
    mock = role == ROLE_GUEST or settings.use_mock_ai or settings.agent_provider == "mock"
    configured = mock or (settings.agent_provider == "openai" and bool(settings.openai_api_key.strip())
                          and bool(settings.agent_model.strip()))
    if role == ROLE_GUEST:
        detail = "Guest plans use local rules. No lead data leaves this demo."
    elif mock:
        detail = "Local rules match your filters against this import. No external AI is used."
    elif not configured:
        detail = "The planning provider is unavailable. Check the configured model and credentials."
    else:
        detail = "OpenAI receives your request and matching company facts to prepare this shortlist."
    return {"mode": "mock" if mock else "openai", "configured": configured,
            "model": MOCK_ASSISTANT_MODEL if mock else settings.agent_model,
            "fallback_enabled": False, "detail": detail,
            "can_run": configured and role in (ROLE_OPERATOR, ROLE_GUEST),
            "max_leads": 5, "max_steps": 6}


@router.post("/plan", response_model=AssistantResult)
def plan(payload: AssistantRequest, session: Session = Depends(get_session)) -> AssistantResult:
    try:
        return run_assistant(session, payload)
    except AssistantError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail) from None
    except AIConfigError:
        raise HTTPException(status_code=503, detail="The assistant provider is not configured.") from None
