"""AI client interface, real-OpenAI implementation, and factory."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import httpx

from app.ai.json_parser import AIOutputTruncated, parse_json_strict
from app.ai.prompts import JSON_SYSTEM_MESSAGE, build_outreach_prompt, build_summary_prompt
from app.core.actor import current_actor
from app.core.config import settings
from app.models.auth import ROLE_GUEST


if TYPE_CHECKING:
    from langchain_core.language_models.chat_models import BaseChatModel


class AIConfigError(RuntimeError):
    """Raised when an AI client cannot be constructed or invoked."""


class AIProviderError(RuntimeError):
    """The provider call failed. The message names only the exception class:
    provider errors can embed request details, so their text is never
    forwarded to API responses."""


class AIClient(ABC):
    """Both summary and outreach generators implement this interface."""

    name: str = "abstract"
    # Concrete provider/model identity for AIOutput.model_revision provenance
    # (Part D). Distinct from `name` ("mock"/"openai", the provider family):
    # this is the specific revision within that provider, e.g. a real model
    # string or a versioned mock-generator tag.
    model_revision: str = "unknown"
    # Phase 10: the adapter applied on top of `model_revision`, or None
    # (recorded in AIOutput.adapter_revision).
    adapter_revision: str | None = None
    # Token usage the provider reported for the most recent call, or None
    # (the mock makes no call). Recorded on the generation's audit event so
    # paid usage is known exactly rather than estimated.
    last_usage: dict[str, Any] | None = None

    def choose_tools(self, messages: list[dict], tools: list[dict]) -> dict:
        raise AIConfigError("This provider does not support the lead assistant's tool calling.")

    @abstractmethod
    def generate_company_summary(self, ctx: dict[str, Any]) -> dict[str, Any]:
        """Return the company-summary JSON object for a grounded context
        (app/ai/grounding.py). The caller validates it before saving."""

    @abstractmethod
    def generate_outreach(self, ctx: dict[str, Any]) -> dict[str, Any]:
        """Return the outreach JSON object for a grounded context. The
        caller validates it before saving."""


class OpenAIClient(AIClient):
    """LangChain chat model for grounded generation and read-only tool selection."""

    name = "openai"

    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        if not api_key:
            raise AIConfigError(
                "USE_MOCK_AI is false but OPENAI_API_KEY is not set. "
                "Either provide a key or flip USE_MOCK_AI=true to use the mock client."
            )
        self._api_key = api_key
        self._model = model
        self.model_revision = model

    @contextmanager
    def _chat_model(self, *, raw_arguments: list[str] | None = None, **options: Any) -> Iterator[BaseChatModel]:
        from langchain.chat_models import init_chat_model
        from langsmith import tracing_context

        self.last_usage = None

        def record_reply(response: httpx.Response) -> None:
            if not response.is_success:
                return
            # Capture only wire-level usage and argument strings. LangChain
            # normalizes JSON whitespace and can infer a missing total_tokens.
            # Our size limit and billing audit both need the provider's values.
            response.read()
            try:
                data = response.json()
                usage = data.get("usage")
                if isinstance(usage, dict):
                    self.last_usage = {
                        "prompt_tokens": usage.get("prompt_tokens"),
                        "completion_tokens": usage.get("completion_tokens"),
                        "total_tokens": usage.get("total_tokens"),
                        "response_model": data.get("model"),
                    }
                if raw_arguments is not None:
                    calls = data["choices"][0]["message"].get("tool_calls") or []
                    raw_arguments.extend(call["function"]["arguments"] for call in calls)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                # Leave malformed response handling to the SDK/model adapter.
                return

        # Imported lead data belongs only in the configured model request.
        with tracing_context(enabled=False), httpx.Client(event_hooks={"response": [record_reply]}) as transport:
            yield init_chat_model(
                self._model, model_provider="openai", api_key=self._api_key,
                http_client=transport, use_responses_api=False, cache=False, **options,
            )

    def _call(self, prompt: str) -> str:
        from openai import LengthFinishReasonError

        try:
            with self._chat_model() as model:
                reply = model.bind(response_format={"type": "json_object"}).invoke([
                    ("system", JSON_SYSTEM_MESSAGE), ("human", prompt),
                ])
            reason = reply.response_metadata.get("finish_reason")
            if reason == "length":
                raise AIOutputTruncated("The model reached its output limit; the draft was discarded.")
            if reason != "stop" or reply.additional_kwargs.get("refusal") or not isinstance(reply.content, str):
                raise ValueError("Incomplete generation")
            return reply.content
        except LengthFinishReasonError:
            # The SDK's structured response parser can reject the reply before
            # LangChain returns an AIMessage. Usage was captured on receipt.
            raise AIOutputTruncated("The model reached its output limit; the draft was discarded.") from None
        except AIOutputTruncated:
            raise
        except Exception as e:  # noqa: BLE001 -- sanitize errors from model initialization and invocation
            raise AIProviderError(f"AI provider request failed ({type(e).__name__}).") from None

    def generate_company_summary(self, ctx: dict[str, Any]) -> dict[str, Any]:
        return parse_json_strict(self._call(build_summary_prompt(ctx)))

    def generate_outreach(self, ctx: dict[str, Any]) -> dict[str, Any]:
        return parse_json_strict(self._call(build_outreach_prompt(ctx)))

    def choose_tools(self, messages: list[dict], tools: list[dict]) -> dict:
        raw_arguments: list[str] = []
        try:
            with self._chat_model(raw_arguments=raw_arguments, base_url="https://api.openai.com/v1", timeout=15.0,
                                  max_retries=0, max_completion_tokens=800) as model:
                planner = model.bind_tools(tools, tool_choice="required", parallel_tool_calls=False)
                reply = planner.invoke(messages)
            if reply.response_metadata.get("finish_reason") not in ("stop", "tool_calls") or reply.invalid_tool_calls:
                raise ValueError("Incomplete or malformed tool response")
            # Only tool requests cross this boundary. The service validates names,
            # arguments and observed IDs before it can execute any of them.
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": call["id"], "type": "function", "function": {
                    "name": call["name"], "arguments": arguments,
                }} for call, arguments in zip(reply.tool_calls, raw_arguments, strict=True)
            ]}
        except Exception:
            raise AIProviderError("The assistant provider could not complete this step.") from None


REAL_PROVIDERS = ("openai", "qwen3-4b-lora-v1")


def get_ai_client() -> AIClient:
    """Pick the client. Called fresh per request.

    USE_MOCK_AI (default true) always wins. With USE_MOCK_AI=false,
    AI_PROVIDER chooses the real provider: "openai" (the default, unchanged
    behaviour) or "qwen3-4b-lora-v1" (Phase 10). Any other value fails
    closed before a network call. With LORA_FALLBACK_TO_MOCK=true, an
    unreachable fine-tuned server selects the mock instead."""
    # Resolve this per actor, including background jobs. Never probe remote
    # inference or initialize a hosted client in a guest workspace.
    if current_actor().role == ROLE_GUEST:
        from app.ai.mock_client import SampleClient

        return SampleClient()
    if settings.use_mock_ai:
        from app.ai.mock_client import MockAIClient

        return MockAIClient()
    if settings.ai_provider == "openai":
        return OpenAIClient(api_key=settings.openai_api_key)
    if settings.ai_provider == "qwen3-4b-lora-v1":
        from app.ai.lora_client import LocalLoRAClient

        if settings.lora_fallback_to_mock:
            from app.ai.status import fine_tuned_reachable

            if not fine_tuned_reachable():
                # Opt-in: the server is down, so draft with the mock generator.
                # The output is recorded as mock (model_used/model_revision).
                from app.ai.mock_client import MockAIClient

                return MockAIClient()

        return LocalLoRAClient(
            base_url=settings.lora_inference_base_url,
            served_model=settings.lora_served_model,
            api_key=settings.lora_inference_api_key,
            timeout_seconds=settings.lora_timeout_seconds,
        )
    raise AIConfigError(
        f"Unknown AI_PROVIDER '{settings.ai_provider}'. Use one of: {', '.join(REAL_PROVIDERS)} "
        "(with USE_MOCK_AI=false), or set USE_MOCK_AI=true."
    )
