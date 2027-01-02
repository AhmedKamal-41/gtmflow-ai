"""Exercise private workspaces through independent, authenticated HTTP clients."""
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.api import auth as auth_api
from app.core.config import settings
from app.models import Lead, LeadBatch, User
from app.services import signup
from tests.conftest import (
    SYNTHETIC_SELLER_PROFILE,
    approve_current_draft,
    create_test_user,
    save_and_activate,
    sign_in,
)


@pytest.fixture()
def accounts(app_client, db_session_factory):
    alice, bob = app_client(), app_client()
    for client, name in ((alice, "alice"), (bob, "bob")):
        create_test_user(db_session_factory, name)
        sign_in(client, name)
    return alice, bob


def _import(client, company):
    csv = (
        "company_name,industry,contact_title,contact_name,contact_email,website,company_size\n"
        f"{company},Healthcare,Practice Manager,Anika Rao,anika@clinic.example,clinic.example,150\n"
    )
    response = client.post("/api/batches/upload", files={"file": ("leads.csv", csv, "text/csv")})
    assert response.status_code == 201, response.text
    batch = response.json()["batch_id"]
    [lead] = client.get(f"/api/leads?batch_id={batch}").json()["items"]
    return batch, lead["id"]


def test_independent_lists_counts_and_a_returning_user(accounts, app_client, db_engine):
    alice, bob = accounts
    a_batch, a_lead = _import(alice, "River Clinic")
    b_batch, b_lead = _import(bob, "Valley Clinic")
    # Check the stored owners independently of API filtering.
    with db_engine.connect() as connection:
        for name, batch, lead in (("alice", a_batch, a_lead), ("bob", b_batch, b_lead)):
            owner = connection.scalar(select(User.id).where(User.username == name))
            assert connection.scalar(select(LeadBatch.workspace_id).where(LeadBatch.id == UUID(batch))) == owner
            assert connection.scalar(select(Lead.workspace_id).where(Lead.id == UUID(lead))) == owner
    for client, batch, lead, other in (
        (alice, a_batch, a_lead, b_batch),
        (bob, b_batch, b_lead, a_batch),
    ):
        for path, expected in (("batches", batch), ("leads", lead), ("inbox", lead)):
            page = client.get(f"/api/{path}?limit=1").json()
            assert page["total"] == 1 and page["items"][0]["id"] == expected
        assert client.get(f"/api/leads?batch_id={other}").json()["total"] == 0
        assert client.get("/api/inbox").json()["counts"]["all"] == 1
    assert bob.get("/api/inbox?q=River").json()["total"] == 0
    assert alice.post("/api/auth/logout").status_code == 204
    returning = app_client()
    sign_in(returning, "alice")
    assert returning.get(f"/api/leads/{a_lead}").status_code == 200
    assert returning.get(f"/api/leads/{b_lead}").status_code == 404


def test_seller_versions_and_activation_sequences_are_private(accounts):
    alice, bob = accounts
    first = save_and_activate(alice, SYNTHETIC_SELLER_PROFILE)
    assert bob.get("/api/seller-profile").status_code == 404
    assert bob.get("/api/seller-profile/status").json()["state"] == "missing"
    # Even the identical template must produce a distinct first revision.
    second = save_and_activate(bob, SYNTHETIC_SELLER_PROFILE)
    assert first["id"] != second["id"] and first["version"] == second["version"] == 1
    assert bob.post("/api/seller-profile/activate", json={
        "seller_profile_id": first["id"], "expected_activation_sequence": 1, "confirm_reviewed": True,
    }).status_code == 404
    changed = save_and_activate(alice, {**SYNTHETIC_SELLER_PROFILE, "company_name": "River Seller"})
    assert changed["version"] == 2
    status = bob.get("/api/seller-profile/status").json()
    assert status["activation_sequence"] == 1 and status["active_profile"]["id"] == second["id"]
    history = bob.get("/api/seller-profile/versions").json()
    assert history["total"] == 1 and history["items"][0]["id"] == second["id"]


def test_rankings_reviews_delivery_and_aggregate_metrics_are_private(accounts):
    alice, bob = accounts
    _, lead = _import(alice, "River Clinic")
    _import(bob, "Valley Clinic")
    for client in (alice, bob):
        save_and_activate(client, SYNTHETIC_SELLER_PROFILE)
    # Both profiles have the same targeting hash. Ranking Alice's entire
    # workspace must not create a ranking or directly affect Bob's counters.
    run = alice.post("/api/scoring/recalculate").json()
    assert run["attempted"] == run["newly_scored"] == 1
    approve_current_draft(alice, lead)
    push = alice.post(f"/api/leads/{lead}/push", json={"integration_type": "slack"}).json()
    assert push["status"] == "mock_success"
    for client, count in ((alice, 1), (bob, 0)):
        ranking = client.get("/api/scoring/profile").json()
        assert ranking["total_leads"] == 1 and ranking["current_rankings"] == count
        assert client.get("/api/leads?fit_band=strong_match").json()["total"] == count
        dashboard = client.get("/api/metrics/dashboard").json()
        assert dashboard["total_leads_uploaded"] == 1
        for key in ("hot_leads", "total_leads_processed", "outreach_generated", "outreach_approved",
                    "approval_events", "mock_messages_delivered", "unique_leads_pushed"):
            assert dashboard[key] == count, key
    response = bob.post(f"/api/pushes/{push['id']}/resolve", json={"resolution": "confirmed_delivered"})
    assert response.status_code == 404


def test_foreign_records_are_absent_from_detail_and_action_routes(accounts):
    alice, bob = accounts
    batch, lead = _import(alice, "River Clinic")
    job = alice.post(f"/api/batches/{batch}/jobs", json={"job_type": "fit_score"}).json()["id"]
    assert bob.get("/api/jobs").json()["total"] == 0
    for path in (
        f"batches/{batch}", f"batches/{batch}/fit-summary", f"batches/{batch}/readiness",
        f"leads/{lead}", f"leads/{lead}/ai-outputs", f"leads/{lead}/review-state",
        f"leads/{lead}/pushes", f"jobs/{job}", f"jobs/{job}/items",
    ):
        assert alice.get(f"/api/{path}").status_code == 200, path
        assert bob.get(f"/api/{path}").status_code == 404, path
    for path, body in (
        (f"leads/{lead}/generate-summary", {}),
        (f"batches/{batch}/fit-score", {}),
        (f"batches/{batch}/jobs", {"job_type": "fit_score"}),
        (f"jobs/{job}/cancel", {}),
        ("assistant/plan", {"batch_id": batch, "request": "Find clinics"}),
    ):
        assert bob.post(f"/api/{path}", json=body).status_code == 404, path
    assert bob.post("/api/batches/upload", data={"resume_batch_id": batch},
                    files={"file": ("resume.csv", "company_name\nTest\n", "text/csv")}).status_code == 404
    assert not alice.get(f"/api/jobs/{job}").json()["cancel_requested"]
    assert alice.get(f"/api/leads/{lead}/ai-outputs").json()["total"] == 0


def _seed_record(db_engine, owner, company):
    # Seed directly to cover guests even when guest CSV uploads are disabled.
    batch_id, lead_id = uuid4(), uuid4()
    with db_engine.begin() as connection:
        connection.execute(LeadBatch.__table__.insert().values(
            workspace_id=owner, id=batch_id, name=company, total_leads=1, processed_leads=1))
        connection.execute(Lead.__table__.insert().values(
            workspace_id=owner, id=lead_id, batch_id=batch_id, company_name=company))
    return str(batch_id), str(lead_id)


def test_guests_accounts_and_legacy_rows_are_mutually_isolated(app_client, db_engine, accounts, monkeypatch):
    enabled = replace(settings, guest_access_enabled=True)
    for module in (auth_api, signup):
        monkeypatch.setattr(module, "settings", enabled)
    alice, bob = accounts
    owned = [(alice, *_import(alice, "River Clinic")), (bob, *_import(bob, "Valley Clinic"))]
    seller = save_and_activate(alice, SYNTHETIC_SELLER_PROFILE)
    for name in ("First guest marker", "Second guest marker"):
        guest = app_client()
        info = guest.post("/api/auth/guest", json={}).json()
        assert info["role"] == "guest"
        active = guest.get("/api/seller-profile/status").json()["active_profile"]
        versions = guest.get("/api/seller-profile/versions").json()["items"]
        assert active is None or active["id"] != seller["id"]
        assert all(version["id"] != seller["id"] for version in versions)
        with db_engine.connect() as connection:
            user_id = connection.scalar(select(User.id).where(User.username == info["username"]))
        assert user_id is not None
        owned.append((guest, *_seed_record(db_engine, user_id, name)))
    legacy = _seed_record(db_engine, UUID(int=0), "Unassigned legacy marker")
    for client, batch, lead in owned:
        # Allow additional, individually seeded demo rows for new guests.
        inbox = client.get("/api/inbox?limit=200").json()
        visible = {item["id"] for item in inbox["items"]}
        assert lead in visible
        assert client.get(f"/api/batches/{batch}").status_code == 200
        assert client.get("/api/metrics/dashboard").json()["total_leads_uploaded"] == len(visible)
        for owner, other_batch, other_lead in [*owned, (None, *legacy)]:
            if client is owner:
                continue
            assert other_lead not in visible
            assert client.get(f"/api/leads/{other_lead}").status_code == 404
            assert client.get(f"/api/batches/{other_batch}").status_code == 404
