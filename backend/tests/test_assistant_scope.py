"""Request fidelity, truthful provider status and explicit draft regeneration."""
from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.ai import status as ai_status
from app.core import config
from app.models import AIOutput, Lead, LeadBatch
from tests.conftest import create_test_user, sign_in
from tests.test_background_jobs import _count, _enqueue, _run
from tests.test_lead_assistant import call, configure, plan, scripted, setup_leads
from tests.test_push_endpoints import _upload


def test_no_silent_industry_fallback_even_outside_seller_targets(client, db_session):
    batch, leads = setup_leads(client)
    no_match = plan(client, batch, "Find Hot real estate leads.").json()
    assert no_match["status"] == "no_matches" and no_match["matched_count"] == 0
    assert no_match["eligible_count"] == 3
    assert no_match["matched_filters"]["industry"] == "Real Estate"
    assert no_match["matched_filters"]["priority"] == "Hot"
    all_hot = plan(client, batch, "Find Hot leads for outreach.").json()
    assert all_hot["matched_count"] == 2
    exact = plan(client, batch, "Find one Hot healthcare lead.").json()
    assert exact["matched_filters"] == {"priority": "Hot", "industry": "Healthcare", "max_leads": 1,
                                        "location": None, "company_name": None}
    assert exact["matched_count"] == 1
    assert [lead["id"] for lead in exact["leads"]] == [leads["Northbridge Clinics"]]
    assert _count(db_session, AIOutput) == 0


def test_named_company_industry_and_location_are_combined(client):
    batch = _upload(client, "Company,Industry,Location\nNorth Clinic,Healthcare,Boston\n"
                            "West Clinic,Healthcare,Seattle\nOther Clinic,Real Estate,Boston\n")["batch_id"]
    match = plan(client, batch, "Find healthcare leads in Boston").json()
    assert match["matched_filters"]["location"] == "Boston"
    assert [lead["company_name"] for lead in match["leads"]] == ["North Clinic"]
    named = plan(client, batch, "Find West Clinic").json()
    assert named["matched_filters"]["company_name"] == "West Clinic"
    assert [lead["company_name"] for lead in named["leads"]] == ["West Clinic"]
    absent = plan(client, batch, "Find West Clinic in Boston").json()
    assert absent["status"] == "no_matches" and absent["matched_count"] == 0


def test_unknowns_and_ambiguous_requests_stop_before_any_planner(client, monkeypatch):
    batch, _ = setup_leads(client)
    provider = scripted(monkeypatch, [])
    for request in ("Find Hot or Warm leads", "Find Hot healthcare leads without email",
                    "Find Hot aerospace leads", "Find leads in Atlantis", "Find Hot, Cold leads", "Find Hot leads in", "Leads with a location",
                    "Find Hot leads with $1M revenue", "Find six leads", "Find 5 leads", "Inspect both sectors"):
        body = plan(client, batch, request, max_leads=2).json()
        assert body["status"] == "clarification_required", request
        assert body["message"] and not body["leads"] and body["matched_count"] == 0
        assert body["steps"][0]["status"] == "refused" and not body["usage"]
    assert provider.calls == 0


def test_hosted_planner_cannot_relax_the_requested_industry(client, monkeypatch):
    batch, leads = setup_leads(client)

    def broad_search(step, messages):
        if step == 1:
            return call("search_leads", {"priority": None, "industry": None, "query": None})
        assert leads["Northbridge Clinics"] in messages[-1]["content"]
        assert leads["Cascade Modular"] not in messages[-1]["content"]
        return call("inspect_leads", {"lead_ids": [leads["Cascade Modular"]]})

    provider = scripted(monkeypatch, broad_search)
    body = plan(client, batch, "Hot healthcare leads").json()
    assert provider.calls == 2 and body["status"] == "stopped" and not body["leads"]


def test_provider_status_names_planner_and_drafting_fallback(client, monkeypatch):
    local = client.get("/api/assistant/status").json()
    assert local["mode"] == "mock" and local["model"].startswith("mock-")
    assert local["fallback_enabled"] is False
    configure(monkeypatch, use_mock_ai=False, agent_provider="openai", agent_model="configured-model",
              openai_api_key="test-only")
    hosted = client.get("/api/assistant/status").json()
    assert hosted["mode"] == "openai" and hosted["model"] == "configured-model" and hosted["can_run"]
    configure(monkeypatch, use_mock_ai=False, agent_provider="openai", openai_api_key="")
    missing = client.get("/api/assistant/status").json()
    assert not missing["configured"] and not missing["can_run"]
    monkeypatch.setattr(ai_status, "settings", replace(config.settings, use_mock_ai=False, ai_provider="openai",
                                                      openai_api_key=""))
    assert client.get("/api/ai/status").json()["mode"] == "unavailable"
    monkeypatch.setattr(ai_status, "settings", replace(config.settings, use_mock_ai=False,
                                                      ai_provider="qwen3-4b-lora-v1", lora_fallback_to_mock=True))
    monkeypatch.setattr(ai_status, "fine_tuned_reachable", lambda: False)
    fallback = client.get("/api/ai/status").json()
    assert fallback["mode"] == "mock" and fallback["fallback_active"] and fallback["model"].startswith("mock-")


def test_eligibility_scope_rank_checks_and_partial_imports(client, db_session, db_session_factory):
    batch = _upload(client)["batch_id"]
    lead_ids = [item["id"] for item in client.get("/api/leads").json()["items"]]
    url = f"/api/batches/{batch}/eligibility"
    counts = client.get(url).json()
    assert counts == {"eligible_count": 3, "total": 3, "existing_drafts": 0, "blocked": 0, "incomplete": False}
    selected = client.get(url, params={"lead_id": lead_ids}).json()
    assert selected["blocked"] == 3 and not selected["eligible_ids"]
    scoped = client.get(url, params={"lead_id": lead_ids, "job_type": "assistant_outreach"}).json()
    assert set(scoped["eligible_ids"]) == set(lead_ids)
    assert client.get(url, params={"lead_id": lead_ids * 10}).status_code == 422
    other = _upload(client)["batch_id"]
    assert client.get(f"/api/batches/{other}/eligibility", params={"lead_id": lead_ids}).status_code == 400
    db_session.get(LeadBatch, UUID(batch)).status = "partial"
    db_session.commit()
    counts = client.get(url).json()
    assert counts["incomplete"] and counts["blocked"] == 3 and counts["eligible_count"] == 0
    assert client.post(f"/api/batches/{batch}/jobs", json={"job_type": "generate_outreach"}).status_code == 409
    create_test_user(db_session_factory, "another-user")
    sign_in(client, "another-user")
    assert client.get(url).status_code == 404


@pytest.mark.parametrize("job_type", ["assistant_outreach", "selected_outreach", "generate_outreach"])
def test_explicit_regeneration_only_changes_existing_eligible_drafts(client, db_session_factory, db_session, job_type):
    batch, leads = setup_leads(client)
    original = leads["Northbridge Clinics"]
    blocked = leads["Cascade Modular"]
    fresh = leads["Vault Outfitters"]
    assert client.post(f"/api/leads/{original}/generate-outreach").status_code == 200
    db_session.get(Lead, UUID(blocked)).status = "do_not_contact"
    db_session.commit()
    url = f"/api/batches/{batch}"
    ids = list(leads.values())
    counts = client.get(url + "/eligibility", params={"lead_id": ids}).json()
    assert counts["existing_ids"] == [original] and counts["eligible_ids"] == [fresh]
    assert counts["blocked_ids"] == [blocked]
    params = {} if job_type == "generate_outreach" else {"lead_ids": ids}
    assert client.post(url + "/jobs", json={"job_type": job_type, "params": {
        **params, "regenerate": "yes"}}).status_code == 400
    job = _enqueue(client, batch, job_type, **params, regenerate=True)
    assert client.post(url + "/jobs", json={"job_type": job_type, "params": params}).status_code == 409
    assert _run(db_session_factory, job["id"]) == "completed"
    info = client.get(f"/api/jobs/{job['id']}").json()
    assert info["drafts_created"] == 1
    assert info["counts"] == {"succeeded": 1, "skipped": 1, "blocked": 1, "pending": 0}
    outputs = db_session.scalars(select(AIOutput)).all()
    assert len(outputs) == 2 and all(str(output.lead_id) == original for output in outputs)
    if job_type != "generate_outreach":
        again = _enqueue(client, batch, job_type, lead_ids=[original])
        assert _run(db_session_factory, again["id"]) == "completed"
        done = client.get(f"/api/jobs/{again['id']}").json()
        assert done["counts"]["skipped"] == 1 and done["drafts_created"] == 0
