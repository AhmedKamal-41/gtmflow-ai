"""The public recovery flow, with a local outbox and no external connections."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import select

from app.api import auth as auth_api
from app.core.config import settings
from app.integrations import email
from app.models import EmailVerification, User, WorkflowEvent
from app.services import auth, signup
from tests.conftest import TEST_PASSWORD, sign_in

EMAIL = "recovery@example.com"
NEW_PASSWORD = "a-very-different-password"


@pytest.fixture()
def configure(monkeypatch):
    def apply(**changes):
        config = replace(settings, **{"self_signup_enabled": True, **changes})
        for module in (signup, auth_api, email):
            monkeypatch.setattr(module, "settings", config)
    apply()
    return apply


@pytest.fixture()
def outbox(monkeypatch, configure):
    sent = []
    monkeypatch.setattr(email, "send_verification_code",
                        lambda to, code, ttl: sent.append(("signup", to, code)))
    monkeypatch.setattr(email, "send_password_reset_code",
                        lambda to, code, ttl: sent.append(("reset", to, code)))
    return sent


def _signup(client, sent, verified=True):
    response = client.post("/api/auth/register", json={"email": EMAIL, "password": TEST_PASSWORD})
    assert response.status_code == 202
    kind, mailbox, code = sent[-1]
    assert (kind, mailbox) == ("signup", EMAIL)
    if verified:
        response = client.post("/api/auth/verify-email", json={"email": EMAIL, "code": code})
        assert response.status_code == 200, response.text
    return code


def _request(client, mailbox=EMAIL):
    return client.post("/api/auth/forgot-password", json={"email": mailbox})


def _reset(client, code, password=NEW_PASSWORD, mailbox=EMAIL):
    return client.post("/api/auth/reset-password", json={"email": mailbox, "code": code, "password": password})


def test_verified_user_can_reset_once_and_all_sessions_are_revoked(
        app_client, configure, outbox, db_session_factory):
    first, second, recovery = app_client(), app_client(), app_client()
    _signup(first, outbox)
    sign_in(second, EMAIL)
    configure(self_signup_enabled=False)
    options = recovery.get("/api/auth/options").json()
    assert options["password_recovery"] and not options["self_signup"]
    known = _request(recovery, EMAIL.upper())
    unknown = _request(recovery, "nobody@example.com")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert len(outbox) == 2
    kind, recipient, code = outbox[-1]
    assert (kind, recipient) == ("reset", EMAIL)
    assert len(code) == 6 and code.isdigit() and code not in known.text
    with db_session_factory() as session:
        user = session.scalar(select(User).where(User.username == EMAIL))
        stored = session.get(EmailVerification, user.id)
        assert stored.code_hash != code and stored.code_hash != signup._code_hash(user, code)
        assert stored.code_hash == signup._code_hash(user, code, recovery=True)
        assert all(code not in str(event.event_data) for event in session.scalars(select(WorkflowEvent)))
    assert _reset(recovery, code, "short").status_code == 422
    assert first.get("/api/auth/session").status_code == 200
    assert second.get("/api/auth/session").status_code == 200
    changed = _reset(recovery, code)
    assert changed.status_code == 200 and set(changed.json()) == {"message"}
    assert "set-cookie" not in changed.headers
    for client in (first, second, recovery):
        assert client.get("/api/auth/session").status_code == 401
    assert _reset(recovery, code).status_code == 400
    assert recovery.post("/api/auth/login", json={"username": EMAIL, "password": TEST_PASSWORD}).status_code == 401
    sign_in(recovery, EMAIL, NEW_PASSWORD)
    with db_session_factory() as session:
        assert session.scalar(select(EmailVerification)) is None


def test_pending_signup_cannot_be_reset_and_recovery_code_cannot_verify(app_client, outbox):
    client = app_client()
    code = _signup(client, outbox, verified=False)
    assert _request(client).status_code == 202 and len(outbox) == 1
    assert _reset(client, code).status_code == 400
    assert client.post("/api/auth/verify-email", json={"email": EMAIL, "code": code}).status_code == 200
    assert _request(client).status_code == 202
    reset_code = outbox[-1][2]
    assert client.post("/api/auth/verify-email", json={"email": EMAIL, "code": reset_code}).status_code == 400
    assert _reset(client, reset_code).status_code == 200


def test_reset_cooldown_expiry_attempt_limit_and_resend(app_client, outbox, monkeypatch):
    client = app_client()
    _signup(client, outbox)
    numbers = iter([12345, 222222, 333333])
    monkeypatch.setattr(signup.secrets, "randbelow", lambda limit: next(numbers))
    now = signup._now()
    monkeypatch.setattr(signup, "_now", lambda: now)
    assert _request(client).status_code == _request(client).status_code == 202
    assert len(outbox) == 2 and outbox[-1][2] == "012345"
    now += timedelta(seconds=signup.RESEND_COOLDOWN_SECONDS + 1)
    assert _request(client).status_code == 202 and outbox[-1][2] == "222222"
    assert _reset(client, "012345").status_code == 400
    for _ in range(signup.MAX_CODE_ATTEMPTS - 1):
        assert _reset(client, "000000").status_code == 400
    assert _reset(client, "222222").status_code == 400
    now += timedelta(seconds=signup.RESEND_COOLDOWN_SECONDS + 1)
    assert _request(client).status_code == 202 and outbox[-1][2] == "333333"
    now += timedelta(minutes=signup.CODE_TTL_MINUTES)
    assert _reset(client, "333333").status_code == 400


def test_disabled_account_and_admin_password_change_invalidate_reset(app_client, outbox, db_session_factory):
    client = app_client()
    _signup(client, outbox)
    _request(client)
    code = outbox[-1][2]
    with db_session_factory() as session:
        user = session.scalar(select(User).where(User.username == EMAIL))
        auth.set_password(session, user, "administrator-updated-password")
        session.commit()
    assert _reset(client, code).status_code == 400
    with db_session_factory() as session:
        user = session.scalar(select(User).where(User.username == EMAIL))
        auth.set_active(session, user, False)
        session.delete(session.get(EmailVerification, user.id))
        session.commit()
    assert _request(client).status_code == 202 and len(outbox) == 2


def test_request_and_reset_are_independently_throttled(app_client, configure, monkeypatch):
    monkeypatch.setattr(auth, "MAX_PEER_ATTEMPTS", 2)
    client = app_client()
    for status in [202, 202, 429]:
        assert _request(client).status_code == status
    for status in [400, 400, 429]:
        assert _reset(client, "000000").status_code == status


def test_delivery_failure_does_not_identify_registered_mailbox(app_client, outbox, monkeypatch, caplog):
    client = app_client()
    _signup(client, outbox)

    def fail(*args):
        raise email.EmailDeliveryError("confidential server response")

    monkeypatch.setattr(email, "send_password_reset_code", fail)
    response = _request(client)
    assert response.status_code == 202 and response.json() == _request(client, "missing@example.com").json()
    assert "confidential" not in response.text + caplog.text


@pytest.mark.parametrize("overrides", [
    {"allow_test_email": False, "session_cookie_secure": False},
    {"allow_test_email": True, "session_cookie_secure": True},
    {"allow_test_email": True, "smtp_host": "smtp.example.invalid", "email_from": "", "smtp_username": ""},
])
def test_absent_or_incomplete_mail_disables_signup_and_recovery(
        app_client, configure, overrides, caplog, capsys):
    configure(**overrides)
    client = app_client()
    options = client.get("/api/auth/options").json()
    assert options["email_delivery"] == "disabled"
    assert not options["self_signup"] and not options["password_recovery"]
    assert client.post("/api/auth/register", json={"email": EMAIL, "password": TEST_PASSWORD}).status_code == 403
    assert client.post("/api/auth/resend-code", json={"email": EMAIL}).status_code == 403
    assert client.post("/api/auth/verify-email", json={"email": EMAIL, "code": "987654"}).status_code == 403
    assert _request(client).status_code == _reset(client, "987654").status_code == 403
    for sender in (email.send_password_reset_code, email.send_verification_code):
        with pytest.raises(email.EmailDeliveryError):
            sender(EMAIL, "987654", 10)
    assert "987654" not in capsys.readouterr().out + caplog.text


def test_concurrent_confirmation_consumes_the_code_once(app_client, db_engine, outbox):
    if db_engine.dialect.name != "postgresql":
        pytest.skip("Requires independent database connections")
    client = app_client()
    _signup(client, outbox)
    _request(client)
    code = outbox[-1][2]
    start = Barrier(2)

    def attempt(other):
        start.wait(timeout=10)
        return _reset(other, code).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, [app_client(), app_client()])) == [200, 400]
