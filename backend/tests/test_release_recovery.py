"""Recovery paths crossing user sessions, import checkpoints and worker leases."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.api import batches
from app.integrations import email
from app.jobs import runner
from app.models import AIOutput, UserSession
from tests.conftest import create_test_user, sign_in
from tests.test_background_jobs import Clock, _batch, _enqueue, _run


def test_upload_timeout_then_expired_session_resumes_only_for_owner(
        client, db_session, db_session_factory, app_client, monkeypatch):
    monkeypatch.setattr(batches, "_WRITE_CHUNK_ROWS", 1)
    original = batches._lead_kwargs

    def timeout(batch_id, row):
        if row.company_name == "Last":
            raise TimeoutError("private database details")
        return original(batch_id, row)

    monkeypatch.setattr(batches, "_lead_kwargs", timeout)
    data = {"mapping": '{"Business":"company_name"}', "duplicate_policy": "skip"}
    files = {"file": ("contacts.csv", b"Business\nFirst\nFirst\nLast\n", "text/csv")}
    url = "/api/batches/upload"
    failure = client.post(url, data=data, files=files)
    assert failure.status_code == 422 and "private database details" not in failure.text
    data["resume_batch_id"] = client.get("/api/batches").json()["items"][0]["id"]
    db_session.scalar(select(UserSession)).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()
    monkeypatch.setattr(batches, "_lead_kwargs", original)
    assert client.post(url, data=data, files=files).status_code == 401
    create_test_user(db_session_factory, "another-owner")
    other = app_client()
    sign_in(other, "another-owner")
    assert other.post(url, data=data, files=files).status_code == 404
    sign_in(client, "test-operator")
    result = client.post(url, data=data, files=files).json()
    assert result["inserted_rows"] == 2 and result["skipped_rows"] == 1
    assert client.get("/api/leads").json()["total"] == 2


def test_regeneration_after_worker_lease_expiration_does_not_repeat_committed_revisions(
        client, db_session_factory, db_session, active_seller_profile):
    batch = _batch(client)
    initial = _enqueue(client, batch, "generate_outreach")
    assert _run(db_session_factory, initial["id"]) == "completed"
    regeneration = _enqueue(client, batch, "generate_outreach", regenerate=True)
    clock = Clock()
    assert _run(db_session_factory, regeneration["id"], clock=clock, item_limit=1) == runner.PAUSED
    clock.advance(61)
    assert _run(db_session_factory, regeneration["id"], worker="replacement", clock=clock) == "completed"
    counts = db_session.execute(select(AIOutput.lead_id, func.count()).group_by(AIOutput.lead_id)).all()
    assert len(counts) == 3 and all(count == 2 for _, count in counts)
    assert client.get(f"/api/jobs/{regeneration['id']}").json()["drafts_created"] == 3


def test_smtp_timeout_never_exposes_message_or_uses_mock_fallback(monkeypatch, caplog, capsys):
    monkeypatch.setattr(email, "settings", replace(email.settings, smtp_host="smtp.example.com",
                                                  email_from="accounts@example.com", allow_test_email=True))

    def timeout(host, port, *, timeout):
        assert timeout == 15
        raise TimeoutError("secret transport details")

    monkeypatch.setattr(email.smtplib, "SMTP", timeout)
    with pytest.raises(email.EmailDeliveryError) as error:
        email.send_password_reset_code("person@example.com", "437125", 10)
    output = caplog.text + capsys.readouterr().out + str(error.value)
    for marker in ("secret transport details", "437125", "person@example.com", "[mock email]"):
        assert marker not in output
