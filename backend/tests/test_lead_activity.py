from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import WorkflowEvent
from tests.conftest import create_test_user, sign_in


def _new(client, name="Example Co"):
    return client.post("/api/leads", json={"company_name": name}).json()["id"]


def _save(client, lead_id, action, **fields):
    return client.post(f"/api/leads/{lead_id}/activity", json={"action": action, **fields})


def _due(client, cutoff, **fields):
    response = client.get("/api/reminders/due", params={"until": cutoff.isoformat(), **fields})
    assert response.status_code == 200, response.text
    return response.json()


def test_outcomes_are_manual_independent_and_idempotent(client, db_session):
    lead = _new(client)
    assert not client.get(f"/api/leads/{lead}/activity").json()["history"]
    assert _save(client, lead, "replied").json()["contacted_at"] is None
    for action in ("contacted", "replied", "converted", "converted"):
        current = _save(client, lead, action)
        assert current.status_code == 200
        assert current.json()[action + "_at"]
    assert [row["action"] for row in current.json()["history"]] == ["converted", "contacted", "replied"]
    events = list(db_session.scalars(select(WorkflowEvent).where(WorkflowEvent.event_type == "lead_converted")))
    assert len(events) == 1
    assert events[0].event_data["occurred_at"]
    assert client.get(f"/api/leads/{lead}").json()["status"] == "new"


def test_rescheduling_clearing_and_pagination(client):
    now = datetime.now(timezone.utc)
    soon, later = now + timedelta(hours=2), now + timedelta(days=2)
    one, two = _new(client), _new(client, "Second")
    for key in (one, two):
        assert _save(client, key, "set_reminder", due_at=soon.isoformat()).status_code == 200
    assert client.get("/api/reminders/due").json()["total"] == 0
    assert _due(client, soon, limit=1)["has_more"]
    assert _due(client, soon, limit=1, offset=1)["total"] == 2
    _save(client, one, "set_reminder", due_at=later.isoformat())
    assert [r["lead_id"] for r in _due(client, soon)["items"]] == [two]
    assert [r["lead_id"] for r in _due(client, later)["items"]] == [two, one]
    assert _save(client, two, "clear_reminder").json()["reminder_at"] is None
    assert not _due(client, soon)["items"]
    assert client.post(f"/api/leads/{one}/archive").status_code == 200
    assert not _due(client, later)["items"]
    assert client.get(f"/api/leads/{one}/activity").status_code == 404


def test_validation_and_contact_hold(client):
    lead = _new(client)
    for when in (None, "2020-01-01T00:00:00Z", "2099-01-01T00:00:00"):
        assert _save(client, lead, "set_reminder", due_at=when).status_code == 422
    assert _save(client, lead, "sent").status_code == 422
    assert _save(client, lead, "contacted", due_at="2099-01-01T00:00:00Z").status_code == 422
    later = datetime.now(timezone.utc) + timedelta(days=1)
    _save(client, lead, "set_reminder", due_at=later.isoformat())
    assert client.patch(f"/api/leads/{lead}", json={"status": "do_not_contact"}).status_code == 200
    assert not _due(client, later)["items"]
    assert _save(client, lead, "contacted").status_code == 409
    assert _save(client, lead, "set_reminder", due_at=later.isoformat()).status_code == 409
    assert _save(client, lead, "clear_reminder").status_code == 200


def test_workspace_and_role_boundaries(client, app_client, db_session_factory):
    lead = _new(client)
    later = datetime.now(timezone.utc) + timedelta(days=1)
    _save(client, lead, "set_reminder", due_at=later.isoformat())
    other = app_client()
    create_test_user(db_session_factory, "other")
    sign_in(other, "other")
    assert not _due(other, later)["items"]
    assert other.get(f"/api/leads/{lead}/activity").status_code == 404
    assert _save(other, lead, "contacted").status_code == 404
    create_test_user(db_session_factory, "reader", "viewer")
    sign_in(other, "reader")
    assert _save(other, lead, "converted").status_code == 403
    client.headers.pop("X-CSRF-Token")
    assert _save(client, lead, "contacted").status_code == 403
