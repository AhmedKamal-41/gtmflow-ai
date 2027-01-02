"""Worker integration tests with isolated users and the real queue."""
from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.ai import client as ai_client
from app.api import auth
from app.core.actor import current_actor
from app.core.workspace import ARCHIVE
from app.jobs import runner, worker
from app.jobs.queue import claim_next
from app.models import AIOutput, BackgroundJob, BackgroundJobItem, Lead, LeadBatch, User, WorkflowEvent
from app.services import ai_generation, signup
from tests.conftest import SYNTHETIC_SELLER_PROFILE, create_test_user, save_and_activate, sign_in
from tests.test_background_jobs import Clock, _batch, _enqueue, _run


def _operator(app_client, factory, username):
    create_test_user(factory, username)
    client = app_client()
    sign_in(client, username)
    return client


def _guest(app_client, monkeypatch):
    settings = replace(auth.settings, guest_access_enabled=True)
    for module in (auth, signup):
        monkeypatch.setattr(module, "settings", settings)
    client = app_client()
    response = client.post("/api/auth/guest", json={})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


def test_one_worker_uses_each_owners_seller_and_keeps_outputs_private(app_client, db_session_factory):
    factory = db_session_factory
    customers = []
    for username in ("first", "second"):
        client = _operator(app_client, factory, username)
        seller = save_and_activate(client, {**SYNTHETIC_SELLER_PROFILE, "company_name": username})
        batch = _batch(client, "company_name,industry\nSame company,Healthcare\n")
        job = _enqueue(client, batch, "generate_outreach")
        customers.append((client, batch, UUID(job["id"]), UUID(seller["id"])))

    before = current_actor()
    for client, batch, job_id, seller_id in customers:
        other = customers[1 if client is customers[0][0] else 0][0]
        assert other.get(f"/api/jobs/{job_id}").status_code == 404
        assert other.post(f"/api/jobs/{job_id}/cancel").status_code == 404
        assert other.post(f"/api/batches/{batch}/jobs", json={"job_type": "generate_outreach"}).status_code == 404
        assert _run(factory, str(job_id)) == "completed"
        assert current_actor() == before
        assert other.get(f"/api/jobs/{job_id}/items").status_code == 404
        assert client.get("/api/jobs").json()["total"] == 1
        with factory() as session:
            job = session.get(BackgroundJob, job_id)
            assert job.workspace_id == job.created_by_user_id == session.get(LeadBatch, UUID(batch)).workspace_id
            [item] = job.items
            output = session.scalars(select(AIOutput).where(AIOutput.lead_id == item.lead_id)).one()
            assert output.seller_profile_id == seller_id
            assert item.workspace_id == output.workspace_id == job.workspace_id


def test_guest_role_and_workspace_survive_recovery(app_client, db_session_factory, monkeypatch):
    client = _guest(app_client, monkeypatch)
    [sample] = client.get("/api/batches").json()["items"]
    batch = sample["id"]
    assert sample["total_leads"] == 10
    job_id = UUID(_enqueue(client, batch, "generate_summary", skip_existing=False)["id"])
    monkeypatch.setattr(ai_client, "settings", replace(ai_client.settings, use_mock_ai=False,
                                                      ai_provider="openai", openai_api_key="test-only"))
    monkeypatch.setattr(ai_client, "OpenAIClient", lambda *a, **k: pytest.fail("Paid guest job"))
    actors = []
    generate = ai_generation.generate_summary_for_lead

    def record_actor(*args, **kwargs):
        actors.append(current_actor())
        return generate(*args, **kwargs)

    monkeypatch.setattr(ai_generation, "generate_summary_for_lead", record_actor)
    clock = Clock()
    assert _run(db_session_factory, str(job_id), clock=clock, item_limit=1) == runner.PAUSED
    clock.advance(61)
    with db_session_factory() as session:
        job = claim_next(session, "replacement", 60, clock=clock)
        assert job.id == job_id
        owner = job.created_by_user_id
    assert runner.run_job(db_session_factory, job_id, "replacement", clock=clock) == "completed"
    assert len(actors) == 10
    with db_session_factory() as session:
        models = session.scalars(select(AIOutput.model_used).where(AIOutput.workspace_id == owner)).all()
        assert len(models) >= 10 and set(models) == {"mock"}
    assert all(a.role == "guest" and a.workspace_id == owner and a.user_id == str(owner) for a in actors)
    with db_session_factory() as session:
        events = session.scalars(select(WorkflowEvent).where(WorkflowEvent.batch_id == UUID(batch))).all()
        assert {"job_enqueued", "job_recovered", "job_completed"} <= {e.event_type for e in events}
        assert all(e.workspace_id == owner for e in events)


def test_guest_job_permissions_checked_at_enqueue_and_execution(app_client, db_session_factory, monkeypatch):
    from app.jobs import handlers

    guest = _guest(app_client, monkeypatch)
    [sample] = guest.get("/api/batches").json()["items"]
    batch = sample["id"]
    job = _enqueue(guest, batch, "fit_score")
    assert guest.post(f"/api/jobs/{job['id']}/cancel").json()["status"] == "cancelled"
    # A handler available to operators does not automatically become
    # available to guests, even if a job was previously queued.
    job = _enqueue(guest, batch, "generate_outreach")
    monkeypatch.setattr(handlers, "GUEST_JOB_TYPES", frozenset())
    forbidden = guest.post(f"/api/batches/{batch}/jobs", json={"job_type": "fit_score"})
    assert forbidden.status_code == 403
    monkeypatch.setattr(runner, "GUEST_JOB_TYPES", frozenset())
    assert _run(db_session_factory, job["id"]) == "failed"
    assert guest.get(f"/api/jobs/{job['id']}/items").json()["total"] == 0


@pytest.mark.parametrize("change", ["disabled", "read_only"])
def test_worker_rechecks_permission_before_processing(change, app_client, db_session_factory):
    client = _operator(app_client, db_session_factory, "rep")
    job_id = UUID(_enqueue(client, _batch(client), "generate_summary")["id"])
    with db_session_factory() as session:
        owner = session.get(User, session.get(BackgroundJob, job_id).created_by_user_id)
        if change == "disabled":
            owner.is_active = False
        else:
            owner.role = "viewer"
        session.commit()
    before = current_actor()
    assert _run(db_session_factory, str(job_id)) == "failed"
    assert current_actor() == before
    with db_session_factory() as session:
        assert session.scalar(select(BackgroundJobItem)) is None
        assert session.scalar(select(AIOutput)) is None
        event = session.scalars(select(WorkflowEvent).where(WorkflowEvent.event_type == "job_failed")).one()
        assert event.workspace_id == session.get(BackgroundJob, job_id).workspace_id


def test_drain_ignores_archived_jobs_and_mismatched_owners(app_client, db_session_factory, monkeypatch):
    first = _operator(app_client, db_session_factory, "first")
    second = _operator(app_client, db_session_factory, "second")
    batch = UUID(_batch(first))
    with db_session_factory() as session:
        archived = LeadBatch(workspace_id=ARCHIVE)
        session.add(archived)
        session.flush()
        owner = session.get(LeadBatch, batch).workspace_id
        other = session.scalar(select(User.id).where(User.username == "second"))
        stale = [
            BackgroundJob(workspace_id=ARCHIVE, batch_id=archived.id, job_type="generate_summary"),
            BackgroundJob(workspace_id=ARCHIVE, batch_id=archived.id, created_by_user_id=owner,
                          job_type="generate_summary"),
            BackgroundJob(workspace_id=owner, batch_id=batch, created_by_user_id=other, job_type="generate_summary"),
        ]
        session.add_all(stale)
        session.flush()
        stale_ids = [j.id for j in stale]
        session.commit()
    valid_id = UUID(_enqueue(second, _batch(second, "company_name\nActive\n"), "generate_summary")["id"])
    monkeypatch.setattr(worker, "get_sessionmaker", lambda: db_session_factory)
    monkeypatch.setattr(worker.signal, "signal", lambda *args: None)
    assert worker.main(["--drain"]) == 0
    with db_session_factory() as session:
        assert all(session.get(BackgroundJob, ident).attempts == 0 for ident in stale_ids)
        assert session.get(BackgroundJob, valid_id).status == "completed"
        assert session.scalars(select(AIOutput)).one().workspace_id == other


def test_recovered_item_cannot_process_another_users_lead(app_client, db_session_factory):
    first = _operator(app_client, db_session_factory, "first")
    second = _operator(app_client, db_session_factory, "second")
    job_id = UUID(_enqueue(first, _batch(first, "company_name\nFirst\n"), "generate_summary")["id"])
    other = UUID(_batch(second, "company_name\nSecond\n"))
    clock = Clock()
    assert _run(db_session_factory, str(job_id), clock=clock, item_limit=0) == runner.PAUSED
    # Simulate a stale item left behind by an earlier import.
    with db_session_factory() as session:
        item = session.scalar(select(BackgroundJobItem).where(BackgroundJobItem.job_id == job_id))
        item.lead_id = session.scalar(select(Lead.id).where(Lead.batch_id == other))
        session.commit()
    clock.advance(61)
    assert _run(db_session_factory, str(job_id), worker="replacement", clock=clock) == "failed"
    with db_session_factory() as session:
        assert session.scalar(select(AIOutput)) is None
