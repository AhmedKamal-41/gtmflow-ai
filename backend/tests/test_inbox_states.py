"""Only the exact current, still-applicable reviewed draft can count as sent."""
from uuid import UUID

from app.models import IntegrationPush, Lead, LeadBatch
from tests.conftest import approve_current_draft, rank_batch


def _page(client, **params):
    response = client.get("/api/inbox", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _batch(client):
    upload = client.post("/api/batches/upload", files={"file": (
        "contacts.csv", b"company_name,industry,company_size,contact_title\n"
                        b"100%_Care,Healthcare,100,Practice Manager\n", "text/csv",
    )})
    assert upload.status_code == 201
    return upload.json()["batch_id"]


def test_sent_is_specific_to_current_approved_content(client, db_session):
    batch = _batch(client)
    rank_batch(client, batch)
    lead = _page(client)["items"][0]
    lead_id = lead["id"]
    path = "/api/leads/" + lead_id
    draft = approve_current_draft(client, lead_id)
    delivered = client.post(path + "/push", json={"force": True})
    assert delivered.status_code == 200, delivered.text
    assert delivered.json()["status"] == "mock_success"
    sent, = _page(client, stage="simulated")["items"]
    assert sent["delivery_mode"] == "mock"
    assert _page(client, stage="sent")["total"] == 0
    stats = client.get("/api/metrics/dashboard").json()["lead_counts"]
    assert stats["approved"] == stats["drafted"] == stats["simulated"] == 1
    assert stats["sent"] == stats["contacted"] == 0
    assert _page(client, actionable=True)["total"] == 0

    change = client.post(f"{path}/ai-outputs/{draft['id']}/revisions", json={
        "expected_content_hash": draft["content_hash"],
        "content": {**draft["content"], "subject": "A different question"},
    })
    assert change.status_code == 201, change.text
    revision = change.json()
    pending, = _page(client, stage="to_review", actionable=True)["items"]
    assert pending["delivery_mode"] is None
    dashboard = client.get("/api/metrics/dashboard").json()
    assert dashboard["outreach_generated"] == 2
    stats = dashboard["lead_counts"]
    assert stats["drafted"] == stats["pending_review"] == 1
    assert stats["approved"] == stats["sent"] == stats["simulated"] == 0
    assert client.post(path + "/approve-outreach", json={
        "ai_output_id": revision["id"], "content_hash": revision["content_hash"],
        "acknowledged_quality_flags": sorted({f["code"] for f in revision["quality_flags"]}),
    }).status_code == 200
    approved, = _page(client, stage="approved", actionable=True)["items"]
    assert approved["delivery_mode"] is None
    assert _page(client)["counts"]["sent"] == 0

    # Simulate a historical ledger entry. A different digest cannot count.
    push = IntegrationPush(lead_id=UUID(lead_id), integration_type="slack", status="success",
                           delivery_mode="real", payload={}, approved_output_id=UUID(revision["id"]),
                           approved_content_hash="a" * 64)
    db_session.add(push)
    db_session.commit()
    assert _page(client)["items"][0]["stage"] == "approved"
    push.approved_content_hash = revision["content_hash"]
    db_session.commit()
    assert _page(client, stage="sent")["items"][0]["delivery_mode"] == "real"
    stats = client.get("/api/metrics/dashboard").json()["lead_counts"]
    assert stats["sent"] == 1 and stats["simulated"] == stats["contacted"] == 0
    db_session.get(Lead, UUID(lead_id)).industry = "Another industry"
    db_session.commit()
    stale, = _page(client, stage="outdated")["items"]
    assert stale["delivery_mode"] is None


def test_actionable_excludes_uncertain_outcomes_and_incomplete_batches(client, db_session):
    batch_id = _batch(client)
    row, = _page(client, stage="needs_score", actionable=True)["items"]
    push = IntegrationPush(lead_id=UUID(row["id"]), integration_type="slack", status="unknown",
                           delivery_mode="real", payload={})
    db_session.add(push)
    db_session.commit()
    page = _page(client, actionable=True)
    assert page["total"] == 0 and page["counts"]["all"] == page["counts"]["delivery_unknown"] == 1
    push.status = "pending"
    db_session.commit()
    assert _page(client, actionable=True)["total"] == 0
    push.status = "failed"
    db_session.commit()
    assert _page(client, actionable=True)["total"] == 1
    db_session.get(LeadBatch, UUID(batch_id)).status = "partial"
    db_session.commit()
    assert _page(client, actionable=True)["total"] == 0
    assert _page(client)["total"] == 1


def test_search_treats_punctuation_literally_and_counts_stay_global(client):
    _batch(client)
    assert client.post("/api/batches/upload", files={"file": (
        "another.csv", b"company_name\nOther Co\n", "text/csv",
    )}).status_code == 201
    for q in ("%", "_", "100%_c"):
        page = _page(client, q=q)
        assert page["total"] == 1 and page["counts"]["all"] == 2
        assert page["items"][0]["company_name"] == "100%_Care"


def test_manual_outcomes_remove_leads_from_today_but_keep_history(client):
    response = client.post("/api/batches/upload", files={"file": (
        "list.csv", b"company_name\nA Clinic\nB Clinic\nC Clinic\nD Clinic\n", "text/csv",
    )})
    assert response.status_code == 201
    rows = _page(client, actionable=True)["items"]
    assert len(rows) == 4
    for lead, action in zip(rows, ("contacted", "replied", "converted")):
        path = f"/api/leads/{lead['id']}/activity"
        assert client.post(path, json={"action": action}).status_code == 200
        assert _page(client, q=lead["company_name"])["total"] == 1
        assert _page(client, q=lead["company_name"], actionable=True)["total"] == 0
    assert _page(client, actionable=True)["total"] == 1
    assert _page(client)["total"] == 4
