"""Deterministic mock AI client. Same input -> same output, always.

Used by default (USE_MOCK_AI=true) so the lead-enrichment flow can be
demoed and tested with no OpenAI key or network access.

Generation is a pure function of the grounded context dict
(app/ai/grounding.py). Never reads the clock, never calls out, never
injects randomness.

Revision history: "mock-deterministic-v1" (recorded on historical rows)
guessed pain points from keywords anywhere in the lead -- including the
company name and industry -- and pitched GTMFlow itself. v2 states only
what the record contains, lists unknowns, and describes the seller only
from the selected seller revision.
"""

from __future__ import annotations

from typing import Any

from app.ai.client import AIClient


def _facts(ctx: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {fact["field"]: fact for fact in ctx["lead_facts"]}


def _value(facts: dict[str, dict[str, Any]], field: str) -> str | None:
    fact = facts.get(field)
    return fact["value"] if fact else None


def _confidence(ctx: dict[str, Any]) -> str:
    structured = [f for f in ctx["lead_facts"] if f["kind"] == "structured_field"]
    return "medium" if len(structured) >= 5 else "low"


def _record_sentence(facts: dict[str, dict[str, Any]]) -> tuple[str, list[str]]:
    """What the record says about the company, and which fact ids that used.
    Free-text fields are never quoted into prose."""
    company = _value(facts, "company_name") or "This company"
    used = ["fact-company_name"] if "company_name" in facts else []
    parts = [f"The imported record lists {company}"]
    for field, template in (
        ("industry", "in {}"),
        ("location", "located in {}"),
        ("company_size", "with a size band of {}"),
    ):
        value = _value(facts, field)
        if value:
            parts.append(template.format(value))
            used.append(f"fact-{field}")
    return " ".join(parts) + ".", used


class MockAIClient(AIClient):
    name = "mock"
    # Bumped only if the deterministic generation logic in this file changes
    # shape in a way that matters for reproducing/explaining a past output.
    model_revision = "mock-deterministic-v2-grounded"

    def choose_tools(self, messages: list[dict], tools: list[dict]) -> dict:
        from app.ai.tool_calling import mock_tool_turn

        return mock_tool_turn(messages)

    def generate_company_summary(self, ctx: dict[str, Any]) -> dict[str, Any]:
        facts = _facts(ctx)
        sentence, _used = _record_sentence(facts)
        seller = ctx.get("seller")

        hypotheses: list[str] = []
        seller_relevance = None
        if seller is not None:
            seller_relevance = (
                f"Compared only with {seller['company_name']}'s stated target "
                "customers. The record does not show interest, need or budget."
            )
            industry = _value(facts, "industry")
            if industry:
                hypotheses.append(
                    f"Unconfirmed: the listed industry ({industry}) may fall "
                    "within the seller's stated target customers."
                )

        return {
            "company_summary": sentence,
            "evidence": [
                {"fact_id": fact["id"], "statement": f"Record field {fact['field']}: {fact['value']}"}
                for fact in ctx["lead_facts"]
            ],
            "unknowns": list(ctx["unknowns"]),
            "hypotheses": hypotheses,
            "seller_relevance": seller_relevance,
            "confidence": _confidence(ctx),
        }

    def generate_outreach(self, ctx: dict[str, Any]) -> dict[str, Any]:
        seller = ctx["seller"]
        facts = _facts(ctx)
        company = _value(facts, "company_name") or "your company"
        contact_name = _value(facts, "contact_name")
        first_name = contact_name.split()[0] if contact_name else ""
        style = ctx.get("writing_preferences") or {}
        tone = style.get("tone", "professional")
        short = style.get("length") == "short"
        used = [facts[field]["id"] for field in ("company_name", "contact_name") if field in facts]
        if not used:
            # Nothing structured to cite; cite the first available fact.
            used = [ctx["lead_facts"][0]["id"]] if ctx["lead_facts"] else []

        capabilities = [] if short else seller["capabilities"][:2]
        claims = [] if short else seller["approved_claims"][:1]

        paragraphs = []
        if seller["profile_kind"] == "demo":
            paragraphs.append(
                "[Demonstration draft generated from a demonstration seller "
                "profile. Not a real offer.]"
            )
        greeting = "Hello" if tone == "direct" else "Hi"
        paragraphs.append(f"{greeting} {first_name or 'there'}{'!' if tone == 'friendly' else ','}")
        intro = {
            "professional": f"I'm writing from {seller['company_name']} about {seller['product_name']}.",
            "friendly": f"I'm with {seller['company_name']}, and I wanted to share {seller['product_name']}.",
            "direct": f"{seller['company_name']} offers {seller['product_name']}.",
        }[tone]
        ask = {
            "professional": f"Would you be open to a brief conversation about how this might work at {company}?",
            "friendly": f"Would you like to see a quick example for {company}?",
            "direct": f"Would {seller['product_name']} be useful at {company}?",
        }[tone]
        if tone == "direct":
            paragraphs.append(ask)
        value = seller["value_proposition"]
        if short:
            # Cite only what is still present. Never truncate a seller claim.
            if len(value.split()) > 25:
                value = ""
            if tone == "professional":
                ask = f"Could this be useful at {company}?"
            elif tone == "friendly":
                ask = f"Want an example for {company}?"
        paragraphs.append(f"{intro} {value}".rstrip())
        signature = seller.get("signature") or f"Best,\n{seller['company_name']}"
        closing = []
        if tone != "direct":
            closing.append(ask)
        elif not short:
            closing.append("I can send a short example if that would help.")
        closing.append(signature)
        # Stay within the schema even with a long offer and signature. Keep
        # references in sync by omitting whole optional statements only.
        remaining = 4000 - len("\n\n".join(paragraphs + closing))
        while capabilities:
            lines = "\n".join(f"• {c['text']}" for c in capabilities)
            if len(lines) + 2 <= remaining:
                paragraphs.append(lines)
                remaining -= len(lines) + 2
                break
            capabilities.pop()
        if claims and len(claims[0]["claim"]) + 2 <= remaining:
            paragraphs.append(claims[0]["claim"])
        else:
            claims = []
        paragraphs.extend(closing)

        call_note = (
            f"{company}: confirm whether {seller['product_name']} is relevant. "
            "Intent, budget and current tools are unknown."
        )
        if not contact_name:
            call_note += " No contact person is on file."

        subject = f"{seller['product_name']} for {company}"
        return {
            "subject": subject if len(subject) <= 200 else seller["product_name"],
            "email_body": "\n\n".join(paragraphs),
            "lead_facts_used": used,
            "capabilities_used": [c["id"] for c in capabilities],
            "claims_used": [c["id"] for c in claims],
            "unknowns_acknowledged": list(ctx["unknowns"]),
            "call_note": call_note,
            "confidence": _confidence(ctx),
        }


class SampleClient(MockAIClient):
    """Short examples for the fixed, fictional GTMFlow sample workspace."""

    model_revision = "mock-guest-sample-v1"

    def generate_outreach(self, ctx: dict[str, Any]) -> dict[str, Any]:
        draft = super().generate_outreach(ctx)
        facts = _facts(ctx)
        company = _value(facts, "company_name")
        contact = _value(facts, "contact_name")
        seller = ctx["seller"]
        if not company or not contact or seller.get("profile_kind") != "demo":
            return draft
        style = ctx.get("writing_preferences") or {}
        tone = style.get("tone", "professional")
        short = style.get("length") == "short"
        salutation = {"friendly": "Hi", "professional": "Hi", "direct": "Hello"}[tone]
        greeting = f"{salutation} {contact.split()[0]}{'!' if tone == 'friendly' else ','}"
        question = {
            "professional": f"How do you decide which prospects to contact first at {company}?",
            "friendly": f"How does your team at {company} pick who to reach out to first?",
            "direct": f"Would a ranked prospect list help {company}?",
        }[tone]
        value = ("GTMFlow ranks leads and drafts an email for your review." if short else
                 "GTMFlow ranks a list against your target customer profile and prepares a first email "
                 "for you to review.")
        invitation = "" if short else "Would it help to see an example with ten sample companies?\n\n"
        draft.update(
            subject=f"How does {company} prioritize new leads?",
            email_body=(
                f"{greeting}\n\n{question} {value}\n\n{invitation}"
                "Best,\nThe GTMFlow team\n\nDemonstration only. Not a real offer."
            ),
            lead_facts_used=[facts[key]["id"] for key in ("company_name", "contact_name")],
            capabilities_used=[item["id"] for item in seller["capabilities"][1:4]],
            claims_used=[],
        )
        return draft
