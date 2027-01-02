"""Startup probes are read-only and run before both cleanup and claiming."""
from threading import Event

import pytest
import sqlalchemy as sa

from app.jobs import worker


@pytest.fixture()
def version(db_engine):
    table = sa.Table("alembic_version", sa.MetaData(), sa.Column("version_num", sa.String(64), primary_key=True))
    table.create(db_engine)
    try:
        yield table
    finally:
        table.drop(db_engine)


@pytest.fixture()
def operations(monkeypatch, db_session_factory):
    calls = []
    monkeypatch.setattr(worker, "get_sessionmaker", lambda: db_session_factory)
    monkeypatch.setattr(worker.signal, "signal", lambda *_: None)
    monkeypatch.setattr(worker, "cleanup_expired_guests", lambda _: calls.append("cleanup"))
    monkeypatch.setattr(worker, "claim_next", lambda *_: calls.append("claim"))
    return calls


def test_unversioned_orm_schema_must_include_worker_columns(db_engine, db_session_factory):
    assert worker._schema_ready(db_session_factory)
    with db_engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE background_jobs RENAME COLUMN workspace_id TO old_owner")
    assert not worker._schema_ready(db_session_factory)


def test_versioned_database_waits_for_committed_heads(version, db_engine, operations, monkeypatch, capsys):
    with db_engine.begin() as conn:
        conn.execute(version.insert().values(version_num="0015_profile_based_ranking"))
    probe = worker._schema_ready
    attempts = []

    def finish_migration_between_attempts(factory):
        ready = probe(factory)
        attempts.append(ready)
        assert not operations
        if not ready:
            with db_engine.begin() as conn:
                conn.execute(version.delete())
                conn.execute(version.insert(), [{"version_num": head} for head in worker._release_heads()])
        return ready

    monkeypatch.setattr(worker, "_schema_ready", finish_migration_between_attempts)
    monkeypatch.setattr(worker, "SCHEMA_POLL_INTERVAL", 0)
    assert worker.main(["--drain"]) == 0
    assert attempts == [False, True]
    assert operations == ["cleanup", "claim"]
    log = capsys.readouterr().out
    assert log.count("waiting_for_schema") == 1
    assert log.index("waiting_for_schema") < log.index("started")


def test_empty_revision_table_times_out_without_writes(version, db_engine, operations, monkeypatch, capsys):
    monkeypatch.setattr(worker, "SCHEMA_TIMEOUT", 0)
    assert worker.main(["--drain"]) == 1
    assert operations == []
    assert "schema_wait_timeout" in capsys.readouterr().out
    with db_engine.connect() as conn:
        assert not conn.execute(sa.select(version)).all()


def test_unavailable_probe_retries_without_logging_connection_details(operations, monkeypatch, capsys):
    attempts = 0

    def flaky_probe(_):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise sa.exc.OperationalError("sensitive statement", {}, OSError("private connection detail"))
        return True

    monkeypatch.setattr(worker, "_schema_ready", flaky_probe)
    monkeypatch.setattr(worker, "SCHEMA_POLL_INTERVAL", 0)
    assert worker.main(["--drain"]) == 0
    assert attempts == 3 and operations == ["cleanup", "claim"]
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.count("waiting_for_schema") == 1
    assert all(token not in output.out for token in ("sensitive", "private", "Traceback"))


def test_sigterm_while_waiting_is_a_clean_stop(operations, monkeypatch, capsys):
    handlers = {}
    monkeypatch.setattr(worker.signal, "signal", lambda signum, fn: handlers.update({signum: fn}))

    class StopDuringWait(Event):
        def wait(self, delay):
            handlers[worker.signal.SIGTERM](worker.signal.SIGTERM, None)
            return super().wait(delay)

    monkeypatch.setattr(worker, "Event", StopDuringWait)
    monkeypatch.setattr(worker, "_schema_ready", lambda _: False)
    assert worker.main(["--drain"]) == 0
    assert operations == []
    assert "schema_wait_timeout" not in capsys.readouterr().out
