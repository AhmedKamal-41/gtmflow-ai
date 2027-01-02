from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from tests.conftest import approve_current_draft, review_json, rank_batch

# These tests generate outreach, which needs an explicitly activated
# seller revision (Phase 5). The fixture activates a synthetic one.
pytestmark = pytest.mark.usefixtures("active_seller_profile")

# Cascade + Northbridge -> Hot, Vault -> Cold.
SCORED_CSV = (
    "company_name,industry,contact_title,contact_name,contact_email,website,company_size,source,notes\n"
    "Cascade Modular,Housing,VP Operations,Sarah Chen,sarah@cascade.com,cascade.com,240,referral,tenant maintenance leasing scheduling pain\n"
    "Northbridge Clinics,Healthcare,Practice Manager,Anika Rao,anika@northbridge.com,northbridge.com,1000+,webinar,patient appointment scheduling intake forms\n"
    "Vault Outfitters,Retail,COO,Jamie Russo,hello@vault.com,vault.com,560,csv,seasonal staff\n"
)

# Two rows; one is missing website + contact_email -> missing_data_rate=50%.
MISSING_CSV = (
    "company_name,industry,contact_email,website\n"
    "FullCo,Housing,owner@fullco.com,fullco.com\n"
    "SparseCo,Healthcare,,\n"
)


def _upload(client: TestClient, csv: str, name: str = "metrics-test") -> dict:
    files = {"file": ("leads.csv", csv.encode("utf-8"), "text/csv")}
    return client.post(
        "/api/batches/upload", files=files, data={"batch_name": name}
    ).json()


def _scored_batch_setup(client: TestClient) -> tuple[str, list[dict]]:
    up = _upload(client, SCORED_CSV)
    batch_id = up["batch_id"]
    rank_batch(client, batch_id)
    leads = client.get(f"/api/leads?batch_id={batch_id}").json()["items"]
    return batch_id, leads


def _lead_by(leads: list[dict], company_name: str) -> dict:
    return next(lead for lead in leads if lead["company_name"] == company_name)


def test_metrics_empty_database_returns_zeros(client: TestClient) -> None:
    body = client.get("/api/metrics/dashboard").json()
    assert body == {
        "lead_counts": {
            "drafted": 0, "pending_review": 0, "approved": 0, "rejected": 0, "outdated": 0,
            "simulated": 0, "sent": 0, "contacted": 0, "replied": 0, "converted": 0,
            "replied_after_contact": 0, "reply_rate": 0.0,
        },
        "total_leads_uploaded": 0,
        "total_leads_processed": 0,
        "hot_leads": 0,
        "warm_leads": 0,
        "cold_leads": 0,
        "outreach_generated": 0,
        "outreach_approved": 0,
        "outreach_rejected": 0,
        "approval_rate": 0.0,
        "leads_pushed": 0,
        "unique_leads_pushed": 0,
        "push_success_rate": 0.0,
        "failed_push_count": 0,
        "estimated_time_saved_minutes": 0,
        "estimated_time_saved_hours": 0.0,
        "average_lead_score": 0.0,
        "missing_data_rate": 0.0,
        "automation_coverage": 0.0,
        "ranking_state": "ready",  # the synthetic profile is active
        "ranking_profile_version": "1",
        "fit_outdated_leads": 0,
        "fit_scored_leads": 0,
        "fit_strong_match": 0,
        "fit_partial_match": 0,
        "fit_weak_match": 0,
        "fit_insufficient_evidence": 0,
        # Phase 11
        "outreach_pending_review": 0,
        "reviewed_approval_rate": 0.0,
        "approval_events": 0,
        "rejection_events": 0,
        "push_unknown_count": 0,
        "push_pending_count": 0,
        "real_messages_delivered": 0,
        "mock_messages_delivered": 0,
        "generation_by_mode": {m: {"drafts_generated": 0, "drafts_approved": 0, "drafts_rejected": 0,
                                   "drafts_pending_review": 0, "approval_rate": 0.0}
                               for m in ("mock", "real", "unknown")},
        "delivery_by_mode": {m: {"attempts": 0, "delivered": 0, "unique_leads_delivered": 0, "failed": 0,
                                 "outcome_unknown": 0, "pending": 0, "success_rate": 0.0}
                             for m in ("mock", "real", "unknown")},
        "data_mode": "empty",
    }


def test_metrics_counts_uploaded_leads(client: TestClient) -> None:
    _upload(client, SCORED_CSV)
    body = client.get("/api/metrics/dashboard").json()
    assert body["total_leads_uploaded"] == 3
    assert body["total_leads_processed"] == 0
    assert body["automation_coverage"] == 0.0


def test_metrics_counts_scored_and_priority(client: TestClient) -> None:
    _scored_batch_setup(client)
    body = client.get("/api/metrics/dashboard").json()
    assert body["total_leads_processed"] == 3
    assert body["hot_leads"] == 2
    assert body["cold_leads"] == 1
    assert body["warm_leads"] == 0
    assert body["automation_coverage"] == 100.0


def test_metrics_average_score(client: TestClient) -> None:
    _, leads = _scored_batch_setup(client)
    scores: list[int] = []
    for lead in leads:
        scores.append(
            client.get(f"/api/leads/{lead['id']}/fit-score").json()["fit_score"]
        )
    expected = round(sum(scores) / len(scores), 1)
    body = client.get("/api/metrics/dashboard").json()
    assert body["average_lead_score"] == expected


def test_metrics_estimated_time_saved(client: TestClient) -> None:
    _scored_batch_setup(client)
    body = client.get("/api/metrics/dashboard").json()
    assert body["estimated_time_saved_minutes"] == 15
    assert body["estimated_time_saved_hours"] == round(15 / 60, 2)


def test_metrics_missing_data_rate(client: TestClient) -> None:
    _upload(client, MISSING_CSV)
    body = client.get("/api/metrics/dashboard").json()
    assert body["total_leads_uploaded"] == 2
    assert body["missing_data_rate"] == 50.0


def test_metrics_counts_outreach_generated(client: TestClient) -> None:
    _, leads = _scored_batch_setup(client)
    client.post(f"/api/leads/{leads[0]['id']}/generate-outreach")
    client.post(f"/api/leads/{leads[1]['id']}/generate-outreach")
    body = client.get("/api/metrics/dashboard").json()
    assert body["outreach_generated"] == 2


def test_metrics_approval_rate_and_counts(client: TestClient) -> None:
    _, leads = _scored_batch_setup(client)
    outputs = [
        client.post(f"/api/leads/{lead['id']}/generate-outreach").json()
        for lead in leads
    ]
    client.post(
        f"/api/leads/{leads[0]['id']}/approve-outreach",
        json=review_json(client, leads[0]['id'], outputs[0]["id"]),
    )
    client.post(
        f"/api/leads/{leads[1]['id']}/approve-outreach",
        json=review_json(client, leads[1]['id'], outputs[1]["id"]),
    )
    client.post(
        f"/api/leads/{leads[2]['id']}/reject-outreach",
        json=review_json(client, leads[2]['id'], outputs[2]["id"], reason="Too generic"),
    )

    body = client.get("/api/metrics/dashboard").json()
    assert body["outreach_generated"] == 3
    assert body["outreach_approved"] == 2
    assert body["outreach_rejected"] == 1
    assert body["approval_rate"] == round((2 / 3) * 100, 2)


def test_metrics_push_success_rate_counts_mock_and_success(
    client: TestClient,
) -> None:
    _, leads = _scored_batch_setup(client)
    hot = _lead_by(leads, "Cascade Modular")
    approve_current_draft(client, hot['id'])  # delivery needs an applicable approval
    client.post(f"/api/leads/{hot['id']}/push", json={"integration_type": "slack"})
    body = client.get("/api/metrics/dashboard").json()
    assert body["leads_pushed"] == 1
    assert body["unique_leads_pushed"] == 1
    assert body["push_success_rate"] == 100.0
    assert body["failed_push_count"] == 0


def test_metrics_unique_leads_pushed_dedupes_repeat_pushes(
    client: TestClient,
) -> None:
    """Same lead delivered twice -> leads_pushed=2, unique_leads_pushed=1.
    Phase 11: the second delivery is an explicit redeliver; a plain repeat
    push is a replay and sends nothing."""
    _, leads = _scored_batch_setup(client)
    hot = _lead_by(leads, "Cascade Modular")
    approve_current_draft(client, hot['id'])  # delivery needs an applicable approval
    client.post(f"/api/leads/{hot['id']}/push", json={"integration_type": "slack"})
    client.post(f"/api/leads/{hot['id']}/push", json={"integration_type": "slack"})  # replay
    assert client.get("/api/metrics/dashboard").json()["leads_pushed"] == 1
    client.post(f"/api/leads/{hot['id']}/push", json={"integration_type": "slack", "redeliver": True})
    body = client.get("/api/metrics/dashboard").json()
    assert body["leads_pushed"] == 2
    assert body["unique_leads_pushed"] == 1
    assert body["push_success_rate"] == 100.0


def test_metrics_failed_push_count_uses_monkeypatched_sender(
    client: TestClient,
    monkeypatch,
) -> None:
    from app.services import integration_push as push_service

    monkeypatch.setattr(
        push_service,
        "send_slack_payload",
        lambda _url, _payload: ("failed", "HTTP 500: simulated"),
    )

    _, leads = _scored_batch_setup(client)
    hot = _lead_by(leads, "Cascade Modular")
    approve_current_draft(client, hot['id'])  # delivery needs an applicable approval
    client.post(f"/api/leads/{hot['id']}/push", json={"integration_type": "slack"})

    body = client.get("/api/metrics/dashboard").json()
    assert body["failed_push_count"] == 1
    assert body["leads_pushed"] == 0
    assert body["unique_leads_pushed"] == 0
    assert body["push_success_rate"] == 0.0


def test_fit_metrics_count_distinct_leads_not_score_rows(client: TestClient) -> None:
    _upload(client, SCORED_CSV)
    lead_ids = [lead["id"] for lead in client.get("/api/leads").json()["items"]]
    for _ in range(3):  # three history rows per lead
        for lead_id in lead_ids:
            assert client.post(f"/api/leads/{lead_id}/fit-score").status_code == 201
    body = client.get("/api/metrics/dashboard").json()
    assert body["fit_scored_leads"] == len(lead_ids)
    assert (
        body["fit_strong_match"] + body["fit_partial_match"]
        + body["fit_weak_match"] + body["fit_insufficient_evidence"]
    ) == len(lead_ids)
    # Ranking again adds history rows, not leads.
    assert body["total_leads_processed"] == len(lead_ids)
    assert body["hot_leads"] == body["fit_strong_match"] == 2


def test_changing_target_preferences_marks_rankings_outdated_in_metrics(client: TestClient) -> None:
    from tests.conftest import activate_preferences

    _scored_batch_setup(client)
    activate_preferences(client, {"industries": ["Retail"], "locations": [], "company_sizes": [],
                                  "contact_roles": [], "keywords": []})
    body = client.get("/api/metrics/dashboard").json()
    assert body["ranking_profile_version"] == "2"
    assert body["fit_outdated_leads"] == 3
    assert body["total_leads_processed"] == body["hot_leads"] == 0  # outdated is not counted as ranked
    client.post("/api/scoring/recalculate")
    body = client.get("/api/metrics/dashboard").json()
    assert (body["fit_outdated_leads"], body["total_leads_processed"], body["hot_leads"]) == (0, 3, 1)


def test_manual_reply_rate_deduplicates_and_keeps_contact_cohort(client, db_session):
    from uuid import UUID
    from datetime import datetime, timedelta, timezone
    from app.models import WorkflowEvent

    _, leads = _scored_batch_setup(client)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    actions = (
        (0, "contacted"), (0, "replied"), (0, "replied"), (0, "converted"),
        (1, "contacted"), (1, "contacted"), (2, "replied"),
    )
    for position, (index, action) in enumerate(actions):
        db_session.add(WorkflowEvent(lead_id=UUID(leads[index]["id"]), event_type=f"lead_{action}",
                                     created_at=start + timedelta(hours=position)))
    db_session.commit()
    stats = client.get("/api/metrics/dashboard").json()["lead_counts"]
    assert stats["contacted"] == stats["replied"] == 2
    assert stats["replied_after_contact"] == stats["converted"] == 1
    assert stats["reply_rate"] == 50
    assert client.post("/api/leads/" + leads[0]["id"] + "/archive").status_code == 200
    after = client.get("/api/metrics/dashboard").json()["lead_counts"]
    assert after["contacted"] == after["replied"] == 1
    assert after["replied_after_contact"] == after["converted"] == after["reply_rate"] == 0
