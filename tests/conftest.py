"""Persisted application tests use disposable PostgreSQL."""

import os
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.fixture(scope="session", autouse=True)
def postgres_schema():
    if "TESTATLAS_TEST_DATABASE_URL" not in os.environ:
        return
    import psycopg

    with psycopg.connect(os.environ["TESTATLAS_TEST_DATABASE_URL"], autocommit=True) as db:
        if db.execute("SELECT to_regclass('public.run_plans')").fetchone()[0] is None:
            db.execute(Path("supabase/tests/bootstrap.sql").read_text())
            for migration in sorted(Path("supabase/migrations").glob("*.sql")):
                db.execute(migration.read_text())


@pytest.fixture(autouse=True)
def postgres_workspace(monkeypatch):
    from testatlas.services import tenant_runtime

    original = tenant_runtime.build_workspace_store
    default_owner = uuid4()

    def workspace(settings, connection_factory=None, *, owner_id=None):
        if connection_factory is not None or settings.tenant_database_host is not None:
            return original(settings, connection_factory, owner_id=owner_id)
        from pg_fixtures import store_for

        return store_for(owner_id or settings.workspace_owner_id or default_owner)

    monkeypatch.setattr(tenant_runtime, "build_workspace_store", workspace)
    for module in (
        "testatlas.sandbox.worker",
        "testatlas.sandbox.execution_worker",
        "testatlas.sandbox.retention",
        "testatlas.sandbox.reconcile",
    ):
        import importlib

        monkeypatch.setattr(importlib.import_module(module), "build_workspace_store", workspace)
