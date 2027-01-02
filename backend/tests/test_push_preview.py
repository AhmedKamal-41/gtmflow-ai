"""Configuration, exact-preview confirmation, privacy and old ledger outcomes."""
from dataclasses import replace

import pytest

from app.services import integration_push as service
from tests.conftest import approve_current_draft, create_test_user, sign_in
from tests.test_phase11_delivery import _hot, _rows, slack  # noqa: F401
from tests.test_push_endpoints import _lead_by, _scored_setup

pytestmark = pytest.mark.usefixtures("active_seller_profile")


def test_real_requires_exact_current_preview_and_never_dispatches_from_batch(client, db_session, slack, monkeypatch):
    lead = _hot(client)
    path = f"/api/leads/{lead['id']}/push"
    preview = client.get(path + "-preview").json()
    assert preview["mode"] == "real" and not preview["requires_confirmation"]
    assert preview["channel"] == "#alerts" and preview["workspace"] == "Sales"
    assert preview["review_url"] == f"https://crm.example.com/leads/{lead['id']}"
    assert preview["review_url"] in preview["text"] and "hooks.slack.com" not in str(preview)
    assert not _rows(db_session)
    assert client.post(path, json={}).status_code == 409
    assert client.post(path, json={"force": True, "redeliver": True}).status_code == 409
    batch = client.post(f"/api/batches/{lead['batch_id']}/push-hot", json={"force": True}).json()
    assert batch["blocked"] == 2 and batch["pushed"] == 0
    body = {"preview_hash": preview["preview_hash"]}
    original = service.settings
    monkeypatch.setattr(service, "settings", replace(original, slack_channel_name="#changed"))
    assert client.post(path, json=body).status_code == 409
    monkeypatch.setattr(service, "settings", replace(original, slack_webhook_url=original.slack_webhook_url + "rotated"))
    assert client.post(path, json=body).status_code == 409
    assert not _rows(db_session) and slack.calls == 0
    monkeypatch.setattr(service, "settings", original)
    sent = client.post(path, json=body).json()
    assert sent["payload"]["text"] == preview["text"] and sent["status"] == "success"
    assert sent["approved_output_id"] == preview["approved_output_id"]
    assert sent["approved_content_hash"] == preview["approved_content_hash"]
    assert client.post(path, json=body).json()["replay"] and slack.calls == 1


def test_missing_configuration_simulates_only_and_cannot_claim_real_delivery(client, slack, monkeypatch):
    lead = _hot(client)
    path = f"/api/leads/{lead['id']}/push"
    original = service.settings
    for changes in ({"slack_workspace_name": ""}, {"slack_channel_name": ""},
                    {"slack_workspace_id": "someone else"}, {"slack_webhook_url": "http://invalid"},
                    {"public_app_url": "https://127.0.0.1"}, {"public_app_url": "http://localhost:3000"}):
        monkeypatch.setattr(service, "settings", replace(original, **changes))
        preview = client.get(path + "-preview").json()
        assert preview["mode"] == "mock" and "Simulation" in preview["channel"]
    assert preview["review_url"] is None and "localhost" not in preview["text"]
    body = {"preview_hash": preview["preview_hash"]}
    assert client.post(path, json=body).json()["status"] == "mock_success"
    monkeypatch.setattr(service, "settings", original)
    assert client.post(path, json=body).status_code == 409 and slack.calls == 0
    live = client.get(path + "-preview").json()
    actual = client.post(path, json={"preview_hash": live["preview_hash"]}).json()
    assert actual["status"] == "success" and not actual["replay"] and slack.calls == 1


def test_unknown_old_draft_prevents_new_draft_delivery(client, slack):
    lead = _hot(client)
    path = f"/api/leads/{lead['id']}/push"
    old = client.get(path + "-preview").json()
    slack.behaviour = "timeout"
    unknown = client.post(path, json={"preview_hash": old["preview_hash"]}).json()
    approve_current_draft(client, lead["id"])
    slack.behaviour = "ok"
    blocked = client.get(path + "-preview")
    assert blocked.status_code == 409 and blocked.json()["detail"]["push_id"] == unknown["id"]
    assert client.post(path, json={"preview_hash": old["preview_hash"], "force": True}).status_code == 409
    assert slack.calls == 1
    assert client.post(f"/api/pushes/{unknown['id']}/resolve",
                       json={"resolution": "confirmed_not_delivered"}).status_code == 200
    assert client.post(path, json={"preview_hash": old["preview_hash"]}).status_code == 409
    current = client.get(path + "-preview").json()
    assert client.post(path, json={"preview_hash": current["preview_hash"]}).json()["status"] == "success"
    assert slack.calls == 2


def test_non_hot_requires_explicit_override_and_cross_workspace_is_private(client, db_session_factory, slack):
    _, leads = _scored_setup(client)
    lead = _lead_by(leads, "Vault Outfitters")
    path = f"/api/leads/{lead['id']}/push"
    preview = client.get(path + "-preview").json()
    assert preview["requires_confirmation"]
    body = {"preview_hash": preview["preview_hash"]}
    assert client.post(path, json=body).status_code == 400
    assert client.post(path, json={**body, "force": True}).json()["status"] == "success"
    create_test_user(db_session_factory, "different-person")
    sign_in(client, "different-person")
    assert client.get(path + "-preview").status_code == 404
    assert client.post(path, json={**body, "force": True}).status_code == 404
    assert slack.calls == 1
