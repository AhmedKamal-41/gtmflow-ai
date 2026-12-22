"""Assistant provider selection and deterministic demonstration tool requests.

The deterministic mock exercises the same tools, but is not an AI model.
Only the service layer may execute a returned tool request.
"""
from __future__ import annotations

import json
import re

from app.ai.client import AIConfigError, OpenAIClient
from app.core.config import settings


def get_agent_client():
    if settings.use_mock_ai or settings.agent_provider == "mock":
        from app.ai.mock_client import MockAIClient

        client = MockAIClient()
        client.model_revision = "mock-lead-assistant-v1"
        return client
    if settings.agent_provider == "openai":
        return OpenAIClient(settings.openai_api_key, model=settings.agent_model)
    raise AIConfigError("AGENT_PROVIDER must be mock or openai.")


def _call(name: str, arguments: dict, step: int) -> dict:
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": f"demo-{step}", "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments)}}]}


def mock_tool_turn(messages: list[dict]) -> dict:
    """A labeled demo: recognizes Hot/Warm/Cold and any of the seller
    profile's target industries named in the request (whole words).

    It never claims to understand arbitrary natural-language constraints.
    """
    task = json.loads(next(m["content"] for m in messages if m["role"] == "user"))
    results = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
    if not results:
        prompt = task["request"].lower()
        priority = next((p for p in ("Hot", "Warm", "Cold") if re.search(rf"\b{p.lower()}\b", prompt)), None)
        targets = (task.get("ranking_profile") or {}).get("industries") or []
        industry = next((t for t in targets if re.search(rf"\b{re.escape(t.lower())}\b", prompt)), None)
        return _call("search_leads", {"query": None, "industry": industry, "priority": priority}, 1)
    last = results[-1]
    if last["tool"] == "search_leads":
        ids = [r["id"] for r in last.get("leads", [])][:task["max_leads"]]
        return _call("inspect_leads", {"lead_ids": ids}, 2) if ids else _call("propose_leads", {"lead_ids": []}, 2)
    ids = [r["id"] for r in last.get("leads", [])][:task["max_leads"]]
    return _call("propose_leads", {"lead_ids": ids}, 3)
