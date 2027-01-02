"""Assistant provider selection and deterministic demonstration tool requests.

The deterministic mock exercises the same tools, but is not an AI model.
Only the service layer may execute a returned tool request.
"""
from __future__ import annotations

import json

from app.ai.client import AIConfigError, OpenAIClient
from app.core.actor import current_actor
from app.core.config import settings
from app.models.auth import ROLE_GUEST

MOCK_ASSISTANT_MODEL = "mock-lead-assistant-v2"


def get_agent_client():
    if current_actor().role == ROLE_GUEST or settings.use_mock_ai or settings.agent_provider == "mock":
        from app.ai.mock_client import MockAIClient

        client = MockAIClient()
        client.model_revision = MOCK_ASSISTANT_MODEL
        return client
    if settings.agent_provider == "openai":
        if not settings.agent_model.strip() or not settings.openai_api_key.strip():
            raise AIConfigError("Configure the planning model and API key before using OpenAI.")
        return OpenAIClient(settings.openai_api_key, model=settings.agent_model)
    raise AIConfigError("AGENT_PROVIDER must be mock or openai.")


def _call(name: str, arguments: dict, step: int) -> dict:
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": f"demo-{step}", "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments)}}]}


def mock_tool_turn(messages: list[dict]) -> dict:
    """The service has already applied every recognized user constraint."""
    task = json.loads(next(m["content"] for m in messages if m["role"] == "user"))
    results = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
    if not results:
        return _call("search_leads", {"query": None, "industry": None, "priority": None}, 1)
    last = results[-1]
    if last["tool"] == "search_leads":
        ids = [r["id"] for r in last.get("leads", [])][:task["max_leads"]]
        return _call("inspect_leads", {"lead_ids": ids}, 2) if ids else _call("propose_leads", {"lead_ids": []}, 2)
    ids = [r["id"] for r in last.get("leads", [])][:task["max_leads"]]
    return _call("propose_leads", {"lead_ids": ids}, 3)
