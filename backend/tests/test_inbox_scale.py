"""The inbox must filter the full private workspace before choosing a page."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select

from app.core.contact_identity import contact_key
from app.models import Lead, LeadBatch
from app.services.fit_scoring import score_leads
from tests.conftest import SYNTHETIC_SELLER_PROFILE, create_test_user, save_and_activate, sign_in


def _inbox(client, **params):
    response = client.get("/api/inbox", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_search_oldest_of_5001_and_find_unblocked_work_past_first_200(
    client, db_session, db_session_factory, app_client,
):
    save_and_activate(client, SYNTHETIC_SELLER_PROFILE)
    owner = db_session_factory.fixture_owners[0]
    first = datetime(2025, 1, 1, 12, tzinfo=timezone.utc)
    batches = [
        {"id": uuid4(), "name": f"Import {day}", "workspace_id": owner,
         "created_at": first + timedelta(days=day)}
        for day in range(26)
    ]
    db_session.execute(LeadBatch.__table__.insert(), batches)
    rows = []
    for index in range(5001):
        day, position = divmod(index, 200)
        company = f"Account {index:04d}" if index else "Zulu Oldest Clinic"
        email = f"lead{index}@example.com"
        rows.append({
            "id": uuid4(), "batch_id": batches[day]["id"], "workspace_id": owner,
            "company_name": company, "industry": "Healthcare", "company_size": "100",
            "contact_name": f"Manager {index}", "contact_title": "Practice Manager",
            "contact_email": email, "contact_key": contact_key(company_name=company, contact_email=email),
            "created_at": batches[day]["created_at"] + timedelta(minutes=1, seconds=position),
            "status": "do_not_contact" if 1 <= index <= 201 else "new",
        })
    db_session.execute(Lead.__table__.insert(), rows)
    # Give the oldest lead 201 equally ranked, but blocked, predecessors.
    ranked = db_session.scalars(select(Lead).where(Lead.id.in_([r["id"] for r in rows[:202]]))).all()
    outcomes = score_leads(db_session, list(ranked), persist=True)
    assert len(outcomes) == 202 and all(result and not error for _, result, error in outcomes)
    db_session.commit()

    page = _inbox(client, limit=1)
    assert page["total"] == page["counts"]["all"] == 5001
    assert len(_inbox(client, offset=5000)["items"]) == 1
    search = _inbox(client, q="oLdEsT")
    assert search["total"] == 1
    oldest = search["items"][0]
    assert oldest["id"] == str(rows[0]["id"])
    assert oldest["batch_name"] == "Import 0"
    assert datetime.fromisoformat(oldest["batch_created_at"]).date() == first.date()
    assert oldest["strongest_match"] == "Industry matches Healthcare"
    assert oldest["missing_fields"] == []
    assert _inbox(client, batch_id=str(batches[-1]["id"]))["total"] == 1
    assert _inbox(client, batch_id=oldest["batch_id"])["total"] == 200
    assert _inbox(client, q="lead5000@example.com")["total"] == 1
    assert client.get("/api/batches?offset=25").json()["items"][0]["id"] == oldest["batch_id"]

    first_hot = _inbox(client, stage="needs_draft", priority="Hot", limit=200)
    assert first_hot["total"] == 202 and all(item["blocked"] for item in first_hot["items"])
    work = _inbox(client, stage="needs_draft", priority="Hot", actionable=True, limit=1)
    assert work["total"] == 1 and work["items"][0]["id"] == oldest["id"]
    assert _inbox(client, stage="needs_score", actionable=True)["total"] == 4799

    create_test_user(db_session_factory, "private-scale")
    other = app_client()
    sign_in(other, "private-scale")
    assert _inbox(other, q="Oldest")["total"] == 0
    assert _inbox(other, batch_id=oldest["batch_id"])["counts"]["all"] == 0
    assert _inbox(other, actionable=True)["total"] == 0


def test_explanations_track_edits_active_targets_and_holds(client):
    save_and_activate(client, SYNTHETIC_SELLER_PROFILE)
    lead = client.post("/api/leads", json={
        "company_name": "Sample Clinic", "industry": "Healthcare", "contact_email": "sam@example.com",
    }).json()
    url = "/api/leads/" + lead["id"]
    row = _inbox(client)["items"][0]
    assert row["strongest_match"] == "Industry matches Healthcare"
    assert row["missing_fields"] == ["Company size", "Contact role"]
    assert client.patch(url, json={"company_size": "100", "contact_title": "Practice Manager"}).status_code == 200
    assert _inbox(client, actionable=True, priority="Hot")["items"][0]["missing_fields"] == []
    assert client.post(url + "/generate-outreach").status_code == 200
    assert _inbox(client, actionable=True, stage="to_review")["total"] == 1

    save_and_activate(client, {
        **SYNTHETIC_SELLER_PROFILE,
        "target_preferences": {**SYNTHETIC_SELLER_PROFILE["target_preferences"],
                               "industries": ["Retail"], "locations": ["Boston"]},
    })
    stale = _inbox(client)["items"][0]
    assert stale["stage"] == "outdated" and stale["ranking_outdated"]
    assert stale["priority"] is None and stale["strongest_match"] is None and stale["missing_fields"] == []
    previous = client.get(url + "/fit-score").json()
    assert not previous["is_current"] and previous["strongest_match"] is None
    assert client.post("/api/scoring/recalculate").json()["newly_scored"] == 1
    fresh = _inbox(client)["items"][0]
    assert fresh["stage"] == "outdated" and not fresh["ranking_outdated"]
    assert fresh["strongest_match"] == "Company size matches 51+ employees"
    assert fresh["missing_fields"] == ["Location"]
    assert client.patch(url, json={"status": "Unsubscribed"}).status_code == 200
    assert _inbox(client)["items"][0]["blocked"]
    assert _inbox(client, actionable=True)["total"] == 0
    assert client.post(url + "/archive").status_code == 200
    assert _inbox(client)["counts"]["all"] == 0
