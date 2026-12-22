"""Exercise the actual LangChain/OpenAI adapter using in-memory HTTP responses."""
import json

import httpx
import pytest
from langsmith import get_tracing_context

from app.ai.client import AIProviderError, OpenAIClient
from app.ai.json_parser import AIOutputTruncated
from app.ai.prompts import JSON_SYSTEM_MESSAGE
from app.services.lead_assistant import TOOLS


def completion(message, finish_reason, usage):
    return httpx.Response(200, json={
        "id": "test-chat", "model": "served-revision", "object": "chat.completion", "created": 1,
        "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish_reason}],
        "usage": usage,
    })


def test_grounded_openai_draft_uses_json_mode_and_tracks_returned_model(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")

    def respond(_, request):
        assert get_tracing_context()["enabled"] is False
        payload = json.loads(request.content)
        assert payload["response_format"] == {"type": "json_object"}
        assert payload["messages"] == [{"role": "system", "content": JSON_SYSTEM_MESSAGE},
                                       {"role": "user", "content": "grounded prompt"}]
        return completion({"content": '{"subject":"A grounded draft"}'}, "stop",
                          {"prompt_tokens": 17, "completion_tokens": 4, "total_tokens": 21})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    client = OpenAIClient("test-only")
    assert json.loads(client._call("grounded prompt")) == {"subject": "A grounded draft"}
    assert client.last_usage == {"prompt_tokens": 17, "completion_tokens": 4, "total_tokens": 21,
                                 "response_model": "served-revision"}


def test_truncated_json_draft_is_rejected_even_if_prefix_is_valid_json(monkeypatch):
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *_:
                        completion({"content": "{}"}, "length", {"prompt_tokens": 8, "completion_tokens": 1}))
    client = OpenAIClient("test-only")
    with pytest.raises(AIOutputTruncated):
        client._call("grounded prompt")
    assert client.last_usage["prompt_tokens"] == 8
    assert client.last_usage["total_tokens"] is None  # the server did not report this


def test_plan_arguments_keep_original_wire_length_for_graph_validation(monkeypatch):
    arguments = ' ' * 2001 + '{"lead_ids":[]}'
    message = {"tool_calls": [{"id": "a", "type": "function",
                               "function": {"name": "propose_leads", "arguments": arguments}}]}
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *_: completion(message, "tool_calls", None))
    client = OpenAIClient("test-only")
    turn = client.choose_tools([{"role": "user", "content": "Find leads"}], TOOLS)
    assert turn["tool_calls"][0]["function"]["arguments"] == arguments
    assert client.last_usage is None


@pytest.mark.parametrize(("arguments", "reason"), [('{"unfinished":', "tool_calls"), ('{"lead_ids":[]}', "length")])
def test_unusable_tool_reply_keeps_only_reported_usage(monkeypatch, arguments, reason):
    message = {"content": "PRIVATE customer details",
               "tool_calls": [{"id": "a", "type": "function",
                               "function": {"name": "propose_leads", "arguments": arguments}}]}
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *_:
                        completion(message, reason, {"prompt_tokens": 10, "completion_tokens": 5}))
    client = OpenAIClient("test-only")
    with pytest.raises(AIProviderError) as error:
        client.choose_tools([{"role": "user", "content": "Find leads"}], TOOLS)
    assert "PRIVATE" not in str(error.value)
    assert client.last_usage["completion_tokens"] == 5
    assert client.last_usage["total_tokens"] is None


def test_assistant_provider_does_not_retry_or_reuse_previous_usage(monkeypatch):
    calls = []

    def unavailable(_, request):
        calls.append(request)
        return httpx.Response(503, json={"error": {"message": "PRIVATE"}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unavailable)
    client = OpenAIClient("test-only")
    client.last_usage = {"total_tokens": 100}
    with pytest.raises(AIProviderError) as error:
        client.choose_tools([{"role": "user", "content": "Find leads"}], TOOLS)
    assert "PRIVATE" not in str(error.value)
    assert len(calls) == 1
    assert client.last_usage is None
