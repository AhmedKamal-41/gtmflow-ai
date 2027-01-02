"""Slack incoming-webhook integration.

Two pure-ish concerns live here:

  * `build_slack_payload`: produces the JSON dict to POST. No I/O, easily
    unit-testable.
  * `send_slack_payload`: dispatches the dict to the webhook URL via httpx
    with a hard timeout, or returns mock_success when no URL is configured.

The DB row + WorkflowEvent + lead-status update live in the service layer
(`app.services.integration_push`), so this module stays composable.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit
from typing import Any
from uuid import UUID

import httpx

SLACK_TIMEOUT_SECONDS = 10.0


def build_lead_url(lead_id: UUID, public_app_url: str = "") -> str | None:
    """Only a configured, public HTTPS application origin is suitable for Slack."""
    try:
        url = urlsplit(public_app_url)
        host = url.hostname or ""
        if (url.scheme != "https" or url.username is not None or url.password is not None
                or url.port not in (None, 443) or url.path not in ("", "/") or url.query or url.fragment
                or not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,}", host)
                or host.endswith((".local", ".localhost", ".internal"))):
            return None
    except ValueError:
        return None
    return f"https://{host}/leads/{lead_id}"


def build_slack_payload(
    *,
    lead_id: UUID,
    company_name: str,
    score: int | None,
    priority: str | None,
    industry: str | None = None,
    contact_name: str | None = None,
    contact_title: str | None = None,
    contact_email: str | None = None,
    fit_reasoning: str | None = None,
    detected_pain_points: list[str] | None = None,
    outreach_subject: str | None = None,
    call_note: str | None = None,
    lead_url: str | None = None,
) -> dict[str, Any]:
    """Return the JSON dict to POST to Slack. Missing optional fields are skipped."""

    heading = "🔥 Hot GTM Lead" if priority == "Hot" else "GTM Lead"
    lines: list[str] = [f"{heading}: {company_name}"]
    if score is not None:
        lines.append(f"Target-customer match: {score}/100 ({priority or 'needs data'})")
    else:
        lines.append("Target-customer match: not ranked against the current seller profile")

    if industry:
        lines.append(f"Industry: {industry}")

    contact_parts: list[str] = []
    if contact_name:
        contact_parts.append(contact_name)
    if contact_title:
        contact_parts.append(contact_title)
    if contact_parts:
        line = "Contact: " + ", ".join(contact_parts)
        if contact_email:
            line += f" ({contact_email})"
        lines.append(line)

    if fit_reasoning:
        lines.append(f"Why it fits: {fit_reasoning}")
    if detected_pain_points:
        lines.append("Pain points: " + ", ".join(detected_pain_points))
    if outreach_subject:
        lines.append(f"Suggested subject: {outreach_subject}")
    if call_note:
        lines.append(f"Call note: {call_note}")

    lines.append("Next step: Review outreach draft in GTMFlow" + (f": {lead_url}" if lead_url else ""))

    return {"text": "\n".join(lines)}


# Errors raised before any byte of the request could reach Slack.
NOT_SENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol)


def send_slack_payload(
    webhook_url: str | None,
    payload: dict[str, Any],
) -> tuple[str, str]:
    """POST the payload; return ``(status, response_text)``.

    status is one of: ``"success"``, ``"mock_success"``, ``"failed"``
    (definitely NOT delivered) or ``"unknown"`` (Phase 11: the request may
    have reached Slack, e.g. a read timeout or a dropped connection after
    sending -- the caller must not resend it automatically).

    Mock mode (no webhook URL configured) returns immediately without any
    network call so demos and tests work out of the box.
    """
    if not webhook_url:
        return "mock_success", "Mocked: Slack webhook URL is not configured."

    try:
        response = httpx.post(
            webhook_url,
            json=payload,
            timeout=SLACK_TIMEOUT_SECONDS,
        )
    except NOT_SENT_ERRORS:
        # No connection was made, so nothing reached Slack. Do not forward
        # exception text: it may embed the webhook URL.
        return "failed", "HTTP error: could not deliver message to Slack webhook."
    except httpx.HTTPError as error:
        # The request may have been sent (timeout while waiting, connection
        # dropped): the outcome cannot be known from here.
        return "unknown", (
            f"Delivery outcome unknown ({type(error).__name__}): the request may have "
            "reached Slack. Not resent automatically."
        )

    if response.status_code >= 400:
        body = (response.text or "").strip()[:200]
        if body:
            return "failed", f"HTTP {response.status_code}: {body}"
        return "failed", f"HTTP {response.status_code}: Slack webhook rejected the request."

    return "success", (response.text or "ok")[:500]
