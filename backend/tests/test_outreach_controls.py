"""Optional writing controls, exact revisions and non-overridable approval guards."""
from uuid import uuid4
import json

import httpx
import pytest

from app.ai.client import OpenAIClient
from app.ai.mock_client import MockAIClient
from app.ai.quality_checks import has_placeholder
from app.core.hashing import content_hash
from tests.conftest import SYNTHETIC_SELLER_PROFILE, save_and_activate
from tests.test_exact_draft_review import approve, edited, reject, revise, state
from tests.test_grounded_generation import ScriptedClient, draft_completion, upload, use_client


SIGNATURE = "Jordan Lee\nSales, Synthetic Seller Co\njordan@seller.example"


def _lead(client):
    save_and_activate(client, {**SYNTHETIC_SELLER_PROFILE, "signature": SIGNATURE.replace("\n", "\r\n")})
    return upload(client)["id"]


def _generate(client, lead, **options):
    response = client.post(f"/api/leads/{lead}/generate-outreach", json=options or None)
    assert response.status_code == 200, response.text
    return response.json()


def test_tone_and_length_preserve_facts_and_exact_signatures(client):
    lead = _lead(client)
    first = _generate(client, lead)
    explicit = _generate(client, lead, tone="professional", length="standard", expected_output_id=first["id"])
    assert first["input_hash"] == explicit["input_hash"]
    assert first["content_hash"] == explicit["content_hash"]
    friendly = _generate(client, lead, tone="friendly", expected_output_id=explicit["id"])
    direct = _generate(client, lead, tone="direct", length="short", expected_output_id=friendly["id"])
    assert friendly["content"]["email_body"] != first["content"]["email_body"]
    assert len(direct["content"]["email_body"].split()) < len(first["content"]["email_body"].split())
    assert direct["input_snapshot"]["writing_preferences"] == {"tone": "direct", "length": "short"}
    for draft in (first, explicit, friendly, direct):
        body = draft["content"]["email_body"]
        assert body.endswith(SIGNATURE) and body.count(SIGNATURE) == 1
        assert draft["input_snapshot"]["lead_facts"] == first["input_snapshot"]["lead_facts"]
        assert draft["content_hash"] == content_hash(draft["content"])
        assert draft["seller_profile_content_hash"] == first["seller_profile_content_hash"]
    assert approve(client, lead, first).status_code == 409
    assert approve(client, lead, direct).status_code == 200
    assert state(client, lead)["approval_applicable"]
    changed = edited(direct, "Hi Sarah,\n\nWould an example be helpful?\n\n" + SIGNATURE)
    revision = revise(client, lead, direct, changed).json()
    assert revision["input_hash"] == direct["input_hash"] and revision["content"] == changed
    assert revision["parent_output_id"] == direct["id"]
    assert not state(client, lead)["approval_applicable"]
    assert approve(client, lead, revision, content_hash=direct["content_hash"]).status_code == 409
    assert approve(client, lead, revision).status_code == 200
    assert client.get(f"/api/leads/{lead}/reviews").json()["total"] == 2
    history = client.get(f"/api/leads/{lead}/ai-outputs").json()
    assert history["total"] == 5 and history["items"][-1]["content"] == first["content"]


def test_provider_prompt_and_formatted_body_are_consistent(client, monkeypatch):
    lead = _lead(client)

    def reply(_, request):
        prompt = json.loads(request.content)["messages"][1]["content"]
        assert "direct tone" in prompt and "under 75 words" in prompt
        assert "jordan@seller.example" not in prompt
        return draft_completion({
            "subject": "Scheduling at Cascade Modular",
            "email_body": "Hello Sarah,\\n\\nWould a scheduling example help?\r\n\r\nBest,\n"
                          + SYNTHETIC_SELLER_PROFILE["company_name"],
            "lead_facts_used": ["fact-company_name", "fact-contact_name"],
            "confidence": "low",
        }, prompt_tokens=120, completion_tokens=40)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)
    use_client(monkeypatch, OpenAIClient(api_key="test", model="stubbed"))
    draft = _generate(client, lead, tone="direct", length="short")
    assert draft["content"]["email_body"] == "Hello Sarah,\n\nWould a scheduling example help?\n\n" + SIGNATURE
    assert approve(client, lead, draft).status_code == 200


def test_invalid_or_stale_regeneration_never_calls_a_provider(client, monkeypatch):
    lead = _lead(client)
    current = _generate(client, lead)
    url = f"/api/leads/{lead}/generate-outreach"
    use_client(monkeypatch, ScriptedClient(outreach=lambda _: pytest.fail("unexpected generation")))
    for invalid in ({"tone": "unknown"}, {"length": "large"}, {"signature": "Not reviewed"}):
        assert client.post(url, json=invalid).status_code == 422
    assert client.post(url, json={"expected_output_id": str(uuid4())}).status_code == 409
    assert state(client, lead)["draft_id"] == current["id"]


def test_regeneration_cannot_overwrite_a_human_edit_during_model_call(client, monkeypatch):
    lead = _lead(client)
    current = _generate(client, lead)

    def concurrent_edit(ctx):
        updated = revise(client, lead, current, edited(current, "A more recent human edit."))
        assert updated.status_code == 201, updated.text
        return MockAIClient().generate_outreach(ctx)

    use_client(monkeypatch, ScriptedClient(outreach=concurrent_edit))
    response = client.post(f"/api/leads/{lead}/generate-outreach", json={"expected_output_id": current["id"]})
    assert response.status_code == 409
    history = client.get(f"/api/leads/{lead}/ai-outputs").json()
    assert history["total"] == 2 and history["items"][0]["content"]["email_body"] == "A more recent human edit."


def test_placeholder_blocks_even_exact_acknowledgement_and_stale_inputs_prevent_approval(client):
    lead = _lead(client)
    original = _generate(client, lead)
    content = edited(original, "Hello {{first_name}},\n\nWould [company] like an example?")
    placeholder = revise(client, lead, original, content).json()
    assert "unresolved_placeholder" in state(client, lead)["delivery_blockers"]
    codes = sorted({flag["code"] for flag in placeholder["quality_flags"]})
    assert "placeholder_text" in codes
    response = approve(client, lead, placeholder, acknowledged_quality_flags=codes)
    assert response.status_code == 409 and "placeholder" in response.json()["detail"]
    assert reject(client, lead, placeholder).status_code == 200
    fixed = revise(client, lead, placeholder, edited(placeholder, "Hello Sarah, would an example help?")).json()
    assert approve(client, lead, fixed).status_code == 200
    assert client.patch(f"/api/leads/{lead}", json={"contact_name": "Someone Else"}).status_code == 200
    assert approve(client, lead, fixed).status_code == 409
    assert not state(client, lead)["approval_applicable"]


def test_placeholder_detection_covers_common_templates_and_preserves_demo_labels():
    for token in ("[First Name]", "<company>", "{contact.name}", "{{company}}", "%FNAME%", "[Your Title]"):
        assert has_placeholder({"subject": token})
        assert has_placeholder({"email_body": token})
    assert not has_placeholder({"email_body": "[Demonstration draft. Not a real offer.]"})


def test_local_long_profile_keeps_complete_signature_and_only_used_references(client):
    profile = {
        **SYNTHETIC_SELLER_PROFILE, "company_name": "S" * 160, "product_name": "P" * 160,
        "value_proposition": "V" * 2000, "signature": "N" * 500,
        "capabilities": ["A" * 500, "B" * 500], "proof_points": [{"claim": "C" * 500, "source": "fixture"}],
    }
    save_and_activate(client, profile)
    lead = upload(client, ("company_name\n" + "F" * 255 + "\n").encode())
    content = _generate(client, lead["id"])["content"]
    assert len(content["subject"]) <= 200 and len(content["email_body"]) <= 4000
    assert content["email_body"].endswith(profile["signature"])
    for i, phrase in enumerate(profile["capabilities"], 1):
        assert (phrase in content["email_body"]) == (f"cap-{i}" in content["capabilities_used"])
    assert ("C" * 500 in content["email_body"]) == ("claim-1" in content["claims_used"])
