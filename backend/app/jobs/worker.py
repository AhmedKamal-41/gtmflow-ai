"""Background job worker.

    python -m app.jobs.worker            # run until stopped (SIGINT/SIGTERM)
    python -m app.jobs.worker --drain    # process every claimable job, then exit

Uses DATABASE_URL and the same AI/Slack configuration as the API: mock AI
and mock Slack unless explicitly configured otherwise. Stopping gracefully
(SIGINT/SIGTERM) finishes the current item and returns the job to the
queue; a killed worker's job is taken over by another worker once its lease
expires (--lease-seconds). Several workers may run at once.

Polling picks only jobs assigned to their creator's private workspace.
Unassigned pre-migration jobs stay in the archive. Each claim runs with
the creator's current role, in a new session scoped to that workspace.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from functools import lru_cache
from pathlib import Path
from threading import Event

from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import Base, get_sessionmaker
from app.jobs.queue import claim_next, new_worker_id
from app.jobs.runner import run_job
from app.services.guest_demo import cleanup_expired_guests

SCHEMA_TIMEOUT = 120.0
SCHEMA_POLL_INTERVAL = 2.0


@lru_cache(maxsize=1)
def _release_heads() -> frozenset[str]:
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic"))
    return frozenset(scripts.get_heads())


def _schema_ready(factory) -> bool:
    """Read-only. A fresh transaction on each attempt sees committed migrations."""
    with factory() as session:
        conn = session.connection()
        if conn.dialect.name == "postgresql":
            # Do not sit behind a migration's exclusive locks indefinitely.
            conn.exec_driver_sql("SET LOCAL statement_timeout = '2s'")
        inspector = inspect(conn)
        if inspector.has_table("alembic_version"):
            current = MigrationContext.configure(conn).get_current_heads()
            return bool(current) and frozenset(current) == _release_heads()
        # Local ORM-created databases have no revision row. An empty or
        # partially initialized database must still wait for the API.
        tables = Base.metadata.tables
        columns = inspector.get_multi_columns(filter_names=list(tables))
        return all(
            set(table.columns.keys()) <= {column["name"] for column in columns.get((table.schema, table.name), [])}
            for table in tables.values()
        )


def _wait_for_schema(factory, stop: Event) -> bool:
    deadline = time.monotonic() + SCHEMA_TIMEOUT
    announced = False
    while not stop.is_set():
        try:
            if _schema_ready(factory):
                return not stop.is_set()
        except (SQLAlchemyError, OSError):
            # Connection failures may include credentials or SQL. Only emit
            # fixed event names, and close the failed session before retrying.
            pass
        if not announced:
            print(json.dumps({"event": "waiting_for_schema"}), flush=True)
            announced = True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(json.dumps({"event": "schema_wait_timeout"}), flush=True)
            return False
        stop.wait(min(remaining, SCHEMA_POLL_INTERVAL))
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.jobs.worker")
    parser.add_argument("--drain", action="store_true", help="exit when no job is claimable")
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--lease-seconds", type=float, default=60.0)
    parser.add_argument("--worker-id", default=None)
    args = parser.parse_args(argv)

    stop = Event()

    def _stop(signum, frame):  # noqa: ARG001
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    worker_id = args.worker_id or new_worker_id()
    factory = get_sessionmaker()
    if not _wait_for_schema(factory, stop):
        return 0 if stop.is_set() else 1
    print(json.dumps({"worker": worker_id, "event": "started"}), flush=True)
    next_cleanup = 0.0
    while not stop.is_set():
        if time.monotonic() >= next_cleanup:
            next_cleanup = time.monotonic() + 300
            try:
                with factory() as session:
                    removed = cleanup_expired_guests(session)
                    session.commit()
                if removed:
                    print(json.dumps({"event": "guest_cleanup", "removed": removed}), flush=True)
            except SQLAlchemyError as exc:
                # Retry maintenance on the next interval without stopping jobs.
                print(json.dumps({"event": "guest_cleanup_failed", "error": type(exc).__name__}), flush=True)
        with factory() as session:
            job = claim_next(session, worker_id, args.lease_seconds)
            job_id = job.id if job else None
        if job_id is None:
            if args.drain:
                break
            stop.wait(args.poll_seconds)
            continue
        outcome = run_job(factory, job_id, worker_id, lease_seconds=args.lease_seconds,
                          should_stop=stop.is_set)
        print(json.dumps({"worker": worker_id, "job_id": str(job_id), "outcome": outcome}), flush=True)
    print(json.dumps({"worker": worker_id, "event": "stopped"}), flush=True)
    return 0


if __name__ == "__main__":
    # Bound libpq connection attempts when the database is still starting.
    os.environ.setdefault("PGCONNECT_TIMEOUT", "3")
    sys.exit(main())
