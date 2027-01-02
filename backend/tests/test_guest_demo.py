"""Guest sessions get a fresh practice workflow and can safely start over."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from app.ai import client as ai_client
from app.api import auth, demo
from app.core.config import settings
from app.core.database import Base
from app.models import BackgroundJob, BackgroundJobItem, Lead, User, UserSession
from app.services import guest_demo, signup


@pytest.fixture()
def start_guest(app_client, monkeypatch):
    config = replace(settings, guest_access_enabled=True, use_mock_ai=False,
                     ai_provider="openai", slack_webhook_url="https://example.invalid")
    for module in (signup, auth, ai_client):
        monkeypatch.setattr(module, "settings", config)
    monkeypatch.setattr(ai_client, "OpenAIClient", lambda **_: pytest.fail("Guest touched the configured model"))

    def start():
        client = app_client()
        res = client.post("/api/auth/guest", json={})
        assert res.status_code == 200, res.text
        client.headers["X-CSRF-Token"] = res.json()["csrf_token"]
        return client
    return start


def _inbox(client):
    inbox = client.get("/api/inbox").json()
    assert inbox["total"] == 10
    assert inbox["ranking"]["state"] == "ready" and inbox["ranking"]["profile_kind"] == "demo"
    assert len({row["company_name"] for row in inbox["items"]}) == 10
    assert all(row["band"] and not row["ranking_outdated"] for row in inbox["items"])
    hot = {row["company_name"]: row["stage"] for row in inbox["items"] if row["priority"] == "Hot"}
    assert hot == {"Quanta Analytics": "to_review", "Loopline Software": "needs_draft"}
    metrics = client.get("/api/metrics/dashboard").json()
    assert metrics["outreach_generated"] == metrics["outreach_pending_review"] == 1
    assert metrics["data_mode"] == "mock_only"
    assert metrics["leads_pushed"] == metrics["outreach_approved"] == 0
    return {UUID(row["id"]) for row in inbox["items"]}


def test_reset_across_two_guests_and_operator(start_guest, client, db_session_factory):
    first, second = start_guest(), start_guest()
    ids, others = _inbox(first), _inbox(second)
    assert ids.isdisjoint(others)
    assert first.post("/api/demo/run").status_code == 403
    assert client.post("/api/demo/reset").status_code == 403
    with db_session_factory() as db:
        lead = db.get(Lead, next(iter(ids)))
        assert lead.contact_email.endswith(".example")
        owner, job_id = lead.workspace_id, uuid4()
        db.add(BackgroundJob(id=job_id, job_type="fit_score", batch_id=lead.batch_id,
                             created_by_user_id=owner, workspace_id=owner, status="queued"))
        db.flush()
        db.add(BackgroundJobItem(job_id=job_id, lead_id=lead.id, position=1, workspace_id=owner))
        db.commit()
    assert first.post("/api/demo/reset").status_code == 409
    assert _inbox(first) == ids
    with db_session_factory() as db:
        db.get(BackgroundJob, job_id).status = "completed"
        db.commit()
    result = first.post("/api/demo/reset")
    assert result.status_code == 200 and result.json() == {"total_leads": 10}
    assert _inbox(first).isdisjoint(ids | others)
    assert _inbox(second) == others
    with db_session_factory() as db:
        assert db.get(BackgroundJob, job_id) is None
        assert not db.scalar(select(BackgroundJobItem.id).where(BackgroundJobItem.job_id == job_id))
        assert not db.scalar(select(Lead.id).where(Lead.id.in_(ids)))


def test_failed_reset_keeps_existing_data_and_failed_login_creates_no_user(
        start_guest, monkeypatch, app_client, db_session_factory):
    first = start_guest()
    ids = _inbox(first)
    monkeypatch.setattr(guest_demo, "score_leads", lambda *args, **kwargs: [])
    assert first.post("/api/demo/reset").status_code == 503
    assert _inbox(first) == ids
    assert app_client().post("/api/auth/guest", json={}).status_code == 503
    with db_session_factory() as db:
        assert len(db.scalars(select(User.id)).all()) == 1


def test_cleanup_only_removes_expired_guests(start_guest, client, db_session_factory):
    first, second = start_guest(), start_guest()
    ids, others = _inbox(first), _inbox(second)
    with db_session_factory() as db:
        expired_id = db.get(Lead, next(iter(ids))).workspace_id
        db.execute(update(UserSession).where(UserSession.user_id == expired_id)
                   .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        db.commit()
        assert guest_demo.cleanup_expired_guests(db) == 1
        db.commit()
        assert db.get(User, expired_id) is None
        assert not db.scalar(select(UserSession.id).where(UserSession.user_id == expired_id))
        for table in Base.metadata.sorted_tables:
            if "workspace_id" in table.c:
                assert not db.scalar(select(table.c.workspace_id).where(table.c.workspace_id == expired_id))
        assert guest_demo.cleanup_expired_guests(db) == 0
    assert first.get("/api/inbox").status_code == 401
    assert _inbox(second) == others
    assert client.get("/api/inbox").status_code == 200


def test_operator_demo_refuses_live_integrations(client, monkeypatch):
    monkeypatch.setattr(demo, "settings", replace(settings, slack_webhook_url="https://example.invalid"))
    assert client.post("/api/demo/run").status_code == 403
    monkeypatch.setattr(demo, "settings", replace(settings, use_mock_ai=False))
    assert client.post("/api/demo/run").status_code == 403


def test_old_shared_guest_session_cannot_enter_or_reset_an_empty_workspace(
        start_guest, app_client, db_session_factory):
    from app.core.workspace import ARCHIVE
    from app.models import WorkflowEvent
    from app.services import auth as auth_service

    with db_session_factory() as db:
        legacy = User(username="old-guest", password_hash="!", role="guest", created_via="guest")
        db.add(legacy)
        db.flush()
        # A shared marker or another guest's seed cannot authorize this cookie.
        db.add(WorkflowEvent(workspace_id=ARCHIVE, event_type="guest_demo_prepared", event_data={}))
        token, _ = auth_service.start_session(db, legacy, client_ip=None, user_agent=None)
        owner = legacy.id

    active = start_guest()
    old = app_client()
    old.cookies.set(auth.COOKIE_NAME, token)
    old.headers["X-CSRF-Token"] = auth_service.csrf_token_for(token)
    assert old.get("/api/auth/session").status_code == 401
    assert old.get("/api/inbox").status_code == 401
    assert old.post("/api/demo/reset").status_code == 401
    assert len(_inbox(active)) == 10
    assert old.post("/api/auth/guest", json={}).status_code == 200
    assert _inbox(old).isdisjoint(_inbox(active))
    with db_session_factory() as db:
        assert db.get(User, owner)
        assert not db.scalar(select(Lead.id).where(Lead.workspace_id == owner))
