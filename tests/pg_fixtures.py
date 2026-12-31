"""Disposable PostgreSQL helpers; labels identify test owners, never databases."""

import os
from datetime import UTC, datetime
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

import psycopg

from testatlas.services.run_store import RunPlanStore


def connection():
    return psycopg.connect(os.environ["TESTATLAS_TEST_DATABASE_URL"], connect_timeout=5)


def owner_for(label):
    owner = label if isinstance(label, UUID) else uuid5(NAMESPACE_URL, str(label))
    with connection() as db:
        db.execute("INSERT INTO auth.users(id) VALUES (%s) ON CONFLICT DO NOTHING", (owner,))
    return owner


def store_for(label):
    return RunPlanStore(connection, owner_for(label))


def dump_store(store):
    import json

    from psycopg import sql

    from testatlas.services.database_backup import TABLES

    data = {}
    with store._connect(readonly=True) as db:
        for table in TABLES:
            rows = db.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))).fetchall()
            data[table] = sorted(rows, key=repr)
    return json.dumps(data, sort_keys=True, default=str).encode()


def unavailable():
    raise psycopg.OperationalError("private-database-details")


def trace_queries(store, monkeypatch):
    from contextlib import contextmanager

    statements = []
    connect = store.connection_factory

    class Proxy:
        def __init__(self, db):
            self.db = db

        def __getattr__(self, name):
            return getattr(self.db, name)

        def execute(self, query, *args, **kwargs):
            statements.append(str(query))
            return self.db.execute(query, *args, **kwargs)

    @contextmanager
    def observed():
        with connect() as db:
            yield Proxy(db)

    monkeypatch.setattr(store, "connection_factory", observed)
    return statements


def rejecting_factory(store, fragment):
    """Inject a statement failure while retaining real PostgreSQL commit/rollback."""
    from contextlib import contextmanager

    connect = store.connection_factory

    class Proxy:
        def __init__(self, db):
            self.db = db

        def __getattr__(self, name):
            return getattr(self.db, name)

        def execute(self, query, *args, **kwargs):
            if fragment in str(query):
                raise psycopg.IntegrityError("controlled-statement-failure")
            return self.db.execute(query, *args, **kwargs)

    @contextmanager
    def failure():
        with connect() as db:
            yield Proxy(db)

    return failure


def seed_execution_jobs(store, plan, count=43):
    ids = [UUID(int=i + 1) for i in range(count)]
    with store._connect() as db:
        for index, job_id in enumerate(ids):
            db.execute(
                "INSERT INTO execution_jobs VALUES (%s,%s,%s,%s,%s,%s,NULL,%s)",
                (
                    str(job_id),
                    str(plan.run_id),
                    plan.inventory.commit_sha,
                    sha256(plan.model_dump_json().encode()).hexdigest(),
                    datetime(2026, 12, 29, tzinfo=UTC).isoformat(),
                    "cancelled" if index else "queued",
                    1 if index else 0,
                ),
            )
    return ids
