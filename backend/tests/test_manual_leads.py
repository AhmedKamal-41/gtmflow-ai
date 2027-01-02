"""End-to-end single-contact behavior across authenticated workspaces."""
from uuid import UUID

from sqlalchemy import func, select

from app.models import Lead, LeadFitScore
from app.models.lead import ContactSuppression
from tests.conftest import SYNTHETIC_SELLER_PROFILE, create_test_user, save_and_activate, sign_in


LEAD = {
    "company_name": "  Example Clinic  ", "industry": "Healthcare", "company_size": "300",
    "website": "https://example.com", "contact_title": "Practice Manager", "contact_name": "Sam",
    "contact_email": " SAM@Example.Com ", "location": "Austin", "notes": " Note ",
    "pain_points": " Scheduling ", "source": "Referral",
}


def add(client, **changes):
    response = client.post("/api/leads", json={**LEAD, **changes})
    assert response.status_code == 201, response.text
    return response.json()


def test_create_edit_validate_and_deduplicate(client):
    for invalid in [{}, {"company_name": " "}, {**LEAD, "contact_email": "no@email"},
                    {**LEAD, "workspace_id": "not-allowed"}]:
        assert client.post("/api/leads", json=invalid).status_code == 422
    lead = add(client)
    assert lead["contact_email"] == "sam@example.com"
    assert lead["company_name"] == "Example Clinic"
    assert lead["cleaned_data"] == {"notes": "Note", "pain_points": "Scheduling"}
    assert lead["status"] == "new"
    url = "/api/leads/" + lead["id"]
    assert client.get(url + "/fit-score").status_code == 404
    assert client.post("/api/leads", json={**LEAD, "company_name": "Duplicate"}).status_code == 409
    two = add(client, contact_email="other@example.com")
    assert two["batch_id"] == lead["batch_id"]
    assert client.patch(url, json={"contact_email": two["contact_email"]}).status_code == 409
    assert client.patch(url, json={"company_name": None}).status_code == 422
    updated = client.patch(url, json={"company_name": "Updated", "notes": "", "location": None})
    assert updated.status_code == 200, updated.text
    assert updated.json()["cleaned_data"] == {"pain_points": "Scheduling"}
    assert updated.json()["contact_email"] == lead["contact_email"]
    assert client.get(url).json() == updated.json()
    assert client.get("/api/leads").json()["total"] == 2


def test_automatic_rank_edit_archive_and_delete(client, db_session):
    save_and_activate(client, SYNTHETIC_SELLER_PROFILE)
    lead = add(client)
    url = "/api/leads/" + lead["id"]
    score = client.get(url + "/fit-score").json()
    assert score["is_current"] and score["fit_score"] == 100
    changes = {"industry": "Retail", "company_size": "12", "contact_title": None}
    assert client.patch(url, json=changes).status_code == 200
    updated = client.get(url + "/fit-score").json()
    assert updated["is_current"] and updated["fit_score"] < score["fit_score"]
    assert db_session.scalar(select(func.count()).select_from(LeadFitScore)) == 2
    assert client.delete(url).status_code == 400
    archived = client.post(url + "/archive")
    assert archived.status_code == 200 and archived.json()["archived_at"]
    assert client.get(url).status_code == client.get(url + "/fit-score").status_code == 404
    assert client.get("/api/leads?sort=fit_score_desc").json()["total"] == 0
    assert client.patch(url, json={"notes": "edited"}).status_code == 404
    assert client.delete(url + "?confirm=true").status_code == 204
    assert client.delete(url + "?confirm=true").status_code == 404
    stored = db_session.get(Lead, UUID(lead["id"]))
    assert stored.deleted_at and stored.contact_email is None and stored.cleaned_data is None
    assert db_session.scalar(select(func.count()).select_from(LeadFitScore)) == 2
    assert add(client)["status"] == "new"


def test_hold_follows_old_and_new_address_across_archive_delete_and_import(client, db_session):
    lead = add(client, status=" Do-NOT_ contact ")
    assert lead["status"] == "do_not_contact"
    url = "/api/leads/" + lead["id"]
    edited = client.patch(url, json={"status": "active", "contact_email": "second@example.com"})
    assert edited.json()["status"] == "do_not_contact"
    assert client.post(url + "/archive").status_code == 200
    assert add(client, contact_email="SECOND@example.com")["status"] == "do_not_contact"
    assert client.delete(url + "?confirm=true").status_code == 204
    lead = add(client)
    assert lead["status"] == "do_not_contact"
    assert client.delete("/api/leads/" + lead["id"] + "?confirm=true").status_code == 204
    assert db_session.scalar(select(func.count()).select_from(ContactSuppression)) == 2
    response = client.post("/api/batches/upload", files={
        "file": ("leads.csv", b"company_name,contact_email\nReadded,sam@example.com\n", "text/csv"),
    })
    assert response.status_code in (200, 201), response.text
    rows = client.get("/api/leads").json()["items"]
    assert len(rows) == 2 and all(row["status"] == "do_not_contact" for row in rows)


def test_holds_normalized_and_private(client, app_client, db_session_factory):
    lead = add(client)
    url = "/api/leads/" + lead["id"]
    duplicate = client.post("/api/leads", json={**LEAD, "status": " Opt_ed-Out "})
    assert duplicate.status_code == 409
    assert client.get(url).json()["status"] == "unsubscribed"
    assert add(client, contact_email=None, status="maybe")["status"] == "needs_review"
    assert add(client, contact_email="third@example.com", status="Dis-Qualified")["status"] == "disqualified"
    create_test_user(db_session_factory, "another-operator")
    other = app_client()
    sign_in(other, "another-operator")
    assert other.patch(url, json={"notes": "x"}).status_code == 404
    assert other.post(url + "/archive").status_code == 404
    assert other.delete(url + "?confirm=true").status_code == 404
    assert add(other)["status"] == "new"
